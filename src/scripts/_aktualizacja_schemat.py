"""Porównanie schematu bazy: zaktualizowanej (dane starej wersji + migracje nowej) ze świeżą
(pusta baza zmigrowana od zera nową wersją).

Moduł jest tylko biblioteką standardową, bo działa na interpreterze nowej wersji obok
`_aktualizacja_wspolne.py`. Porównuje: tabele, kolumny (nazwa, typ, NOT NULL, wartość domyślna,
klucz główny, kolumna ukryta), klucze obce, indeksy (unikalność, częściowość, kolumny), jawne
indeksy, wyzwalacze i widoki (SQL po normalizacji), ograniczenia CHECK wyciągnięte z SQL tabeli,
flagi AUTOINCREMENT i WITHOUT ROWID.

Kolejność kolumn NIE jest błędem: `ALTER TABLE ADD COLUMN` dopisuje kolumnę na końcu, więc
zaktualizowana tabela ma inną kolejność niż świeża. Zmiana kolejności wraca jako INFO.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

_IF_NOT_EXISTS = re.compile(r"\bIF NOT EXISTS\b", re.IGNORECASE)
_CHECK = re.compile(r"\bCHECK\s*\(", re.IGNORECASE)
_AUTOINCREMENT = re.compile(r"\bAUTOINCREMENT\b", re.IGNORECASE)


def _koniec_literalu(sql: str, start: int, znak: str) -> int:
    """Indeks za zamykającym cudzysłowem; podwojony znak to escape, nie koniec."""
    j = start + 1
    while True:
        k = sql.find(znak, j)
        if k == -1:
            return len(sql)
        if k + 1 < len(sql) and sql[k + 1] == znak:
            j = k + 2
            continue
        return k + 1


def normalizuj_sql(sql: str) -> str:
    """Postać SQL do porównania: bez komentarzy, bez cudzysłowów nazw, białe znaki zwinięte,
    bez `IF NOT EXISTS` i bez średnika na końcu.

    Cudzysłowy zdejmowane są z nazw (`"x"` i `x` to ta sama nazwa), a literały tekstowe
    zostają nietknięte. RENAME przepisuje SQL tabeli w `sqlite_master` z cudzysłowami, a komentarze
    w migracjach nie są częścią schematu, więc różnice zapisu są szumem i nie wolno ich liczyć."""
    wynik: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        if sql.startswith("--", i):
            koniec = sql.find("\n", i)
            i = n if koniec == -1 else koniec
            wynik.append(" ")
        elif sql.startswith("/*", i):
            koniec = sql.find("*/", i + 2)
            i = n if koniec == -1 else koniec + 2
            wynik.append(" ")
        elif sql[i] == "'":
            koniec = _koniec_literalu(sql, i, "'")
            wynik.append(sql[i:koniec])
            i = koniec
        elif sql[i] == '"':
            # Zawartość nazwy bez cudzysłowów; niedomknięty cudzysłów bierze resztę tekstu.
            koniec = _koniec_literalu(sql, i, '"')
            domkniety = koniec <= n and koniec - 1 > i and sql[koniec - 1] == '"'
            wynik.append(sql[i + 1 : koniec - 1] if domkniety else sql[i + 1 : koniec])
            i = koniec
        else:
            wynik.append(sql[i])
            i += 1
    tekst = " ".join("".join(wynik).split())
    tekst = " ".join(_IF_NOT_EXISTS.sub(" ", tekst).split())
    return tekst.rstrip(";").rstrip()


def _wyrazenia_check(sql: str) -> list[str]:
    """Treści wszystkich `CHECK (…)` z SQL tabeli, kolumnowych i tabelowych, posortowane.
    Nawiasy liczone z pominięciem literałów, więc `CHECK (x IN ('(', ')'))` daje pełną treść."""
    wynik: list[str] = []
    for dopasowanie in _CHECK.finditer(sql):
        poczatek = dopasowanie.end() - 1
        glebokosc, w_literale, j = 0, False, poczatek
        while j < len(sql):
            znak = sql[j]
            if znak == "'":
                w_literale = not w_literale
            elif not w_literale:
                if znak == "(":
                    glebokosc += 1
                elif znak == ")":
                    glebokosc -= 1
                    if glebokosc == 0:
                        break
            j += 1
        wynik.append(sql[poczatek + 1 : j].strip())
    return sorted(wynik)


def _cytuj(nazwa: str) -> str:
    return '"' + nazwa.replace('"', '""') + '"'


def _opis_tabeli(conn: sqlite3.Connection, nazwa: str, sql_norm: str) -> dict[str, Any]:
    kolumny: dict[str, dict[str, Any]] = {}
    kolejnosc: list[str] = []
    for _cid, kolumna, typ, notnull, dflt, pk, ukryta in conn.execute(
        f"PRAGMA table_xinfo({_cytuj(nazwa)})"
    ):
        kolumny[kolumna] = {
            "typ": (typ or "").upper(),
            "not_null": bool(notnull),
            "domyslna": None if dflt is None else normalizuj_sql(str(dflt)),
            "klucz": pk,
            "ukryta": ukryta,
        }
        kolejnosc.append(kolumna)
    fk = sorted(
        (
            (str(r[2]), str(r[3]), None if r[4] is None else str(r[4]), str(r[5]), str(r[6]), str(r[7]))
            for r in conn.execute(f"PRAGMA foreign_key_list({_cytuj(nazwa)})")
        ),
        key=repr,
    )
    indeksy = []
    for _seq, iname, unikalny, _pochodzenie, czesciowy in conn.execute(
        f"PRAGMA index_list({_cytuj(nazwa)})"
    ):
        kolumny_indeksu = tuple(
            None if r[2] is None else str(r[2])
            for r in conn.execute(f"PRAGMA index_info({_cytuj(iname)})")
        )
        indeksy.append((bool(unikalny), bool(czesciowy), kolumny_indeksu))
    return {
        "kolumny": kolumny,
        "kolejnosc": kolejnosc,
        "fk": fk,
        "indeksy": sorted(indeksy, key=repr),
        "checki": _wyrazenia_check(sql_norm),
        "autoincrement": bool(_AUTOINCREMENT.search(sql_norm)),
        "bez_rowid": "WITHOUT ROWID" in sql_norm.upper(),
    }


def zrzut_schematu(conn: sqlite3.Connection) -> dict[str, Any]:
    """Schemat bazy: tabele (z opisem kolumn), jawne indeksy, wyzwalacze i widoki (SQL znormalizowany).
    Pomija `schema_migrations` i obiekty `sqlite_*` (tabela licznika i indeksy automatyczne)."""
    tabele: dict[str, Any] = {}
    indeksy_jawne: dict[str, str] = {}
    wyzwalacze: dict[str, str] = {}
    widoki: dict[str, str] = {}
    wiersze = conn.execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\' AND name <> 'schema_migrations' ORDER BY name"
    ).fetchall()
    for typ, nazwa, sql in wiersze:
        if sql is None:
            continue
        sql_norm = normalizuj_sql(sql)
        if typ == "table":
            tabele[nazwa] = _opis_tabeli(conn, nazwa, sql_norm)
        elif typ == "index":
            indeksy_jawne[nazwa] = sql_norm
        elif typ == "trigger":
            wyzwalacze[nazwa] = sql_norm
        elif typ == "view":
            widoki[nazwa] = sql_norm
    return {
        "tabele": tabele,
        "indeksy_jawne": indeksy_jawne,
        "wyzwalacze": wyzwalacze,
        "widoki": widoki,
    }


def _roznica_zbiorow(etykieta: str, a: set[str], b: set[str]) -> list[str]:
    """Nazwy obecne tylko po jednej stronie. `a` to zaktualizowana, `b` to świeża."""
    bledy = []
    for x in sorted(a - b):
        bledy.append(f"SCHEMAT {etykieta} {x}: jest w zaktualizowanej, brak w świeżej")
    for x in sorted(b - a):
        bledy.append(f"SCHEMAT {etykieta} {x}: brak w zaktualizowanej, jest w świeżej")
    return bledy


def porownaj_schemat(zaktualizowana: dict[str, Any], swieza: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Zwraca (błędy, informacje). Każda różnica spoza kolejności kolumn jest błędem z obiema treściami."""
    bledy: list[str] = []
    info: list[str] = []
    za, sw = "zaktualizowana", "świeża"
    tz, ts = zaktualizowana["tabele"], swieza["tabele"]
    bledy.extend(_roznica_zbiorow("tabela", set(tz), set(ts)))
    for t in sorted(set(tz) & set(ts)):
        a, b = tz[t], ts[t]
        bledy.extend(_roznica_zbiorow(f"{t}: kolumna", set(a["kolumny"]), set(b["kolumny"])))
        for kolumna in sorted(set(a["kolumny"]) & set(b["kolumny"])):
            if a["kolumny"][kolumna] != b["kolumny"][kolumna]:
                bledy.append(
                    f"SCHEMAT {t}.{kolumna}: {za}={a['kolumny'][kolumna]} {sw}={b['kolumny'][kolumna]}"
                )
        if set(a["kolumny"]) == set(b["kolumny"]) and a["kolejnosc"] != b["kolejnosc"]:
            info.append(f"INFO kolejność kolumn {t}: {za} {a['kolejnosc']} {sw} {b['kolejnosc']}")
        if a["fk"] != b["fk"]:
            bledy.append(f"SCHEMAT {t}: klucze obce: {za}={a['fk']} {sw}={b['fk']}")
        if a["indeksy"] != b["indeksy"]:
            bledy.append(f"SCHEMAT {t}: indeksy: {za}={a['indeksy']} {sw}={b['indeksy']}")
        if a["checki"] != b["checki"]:
            bledy.append(
                f"SCHEMAT {t}: CHECK: {za}={a['checki']} {sw}={b['checki']} "
                f"(tylko {za}: {sorted(set(a['checki']) - set(b['checki']))}, "
                f"tylko {sw}: {sorted(set(b['checki']) - set(a['checki']))})"
            )
        if a["autoincrement"] != b["autoincrement"]:
            bledy.append(f"SCHEMAT {t}: AUTOINCREMENT: {za}={a['autoincrement']} {sw}={b['autoincrement']}")
        if a["bez_rowid"] != b["bez_rowid"]:
            bledy.append(f"SCHEMAT {t}: WITHOUT ROWID: {za}={a['bez_rowid']} {sw}={b['bez_rowid']}")
    for klucz, etykieta in (
        ("indeksy_jawne", "indeks"),
        ("wyzwalacze", "wyzwalacz"),
        ("widoki", "widok"),
    ):
        da, db_ = zaktualizowana[klucz], swieza[klucz]
        bledy.extend(_roznica_zbiorow(etykieta, set(da), set(db_)))
        for nazwa in sorted(set(da) & set(db_)):
            if da[nazwa] != db_[nazwa]:
                bledy.append(f"SCHEMAT {etykieta} {nazwa}: {za}={da[nazwa]!r} {sw}={db_[nazwa]!r}")
    return bledy, info

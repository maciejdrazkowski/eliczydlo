"""SQL pliku `web.db`: konta, drugie składniki, sesje i dziennik logowań.

Plik jest wspólny z dotychczasowym programem, więc układ wersji 3 (`PRAGMA user_version`)
zostaje bez zmian. Zapisy tu nie otwierają własnej transakcji: transakcję składa wołający
(`silnik.transakcja`), bo rejestracja zapisuje składnik, kody i sesję jednym blokiem.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.silnik.baza.chwila import chwila_utc

WERSJA_SCHEMATU = 3

SCHEMAT = """
CREATE TABLE konto (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login TEXT NOT NULL UNIQUE CHECK (length(login) > 0),
    haslo_hash TEXT NOT NULL,
    zablokowane_do TEXT,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    bledy_drugiego INTEGER NOT NULL DEFAULT 0 CHECK (bledy_drugiego >= 0),
    proba_ts TEXT
);
CREATE TABLE drugi_skladnik (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    konto_id INTEGER NOT NULL REFERENCES konto (id),
    rodzaj TEXT NOT NULL CHECK (rodzaj IN ('totp', 'webauthn')),
    dane TEXT NOT NULL,
    utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE TABLE sesja (
    skrot_tokenu TEXT PRIMARY KEY,
    konto_id INTEGER NOT NULL REFERENCES konto (id),
    stan TEXT NOT NULL CHECK (stan IN ('drugi_skladnik', 'rejestracja', 'zalogowana')),
    entity_id TEXT NOT NULL,
    csrf TEXT NOT NULL CHECK (length(csrf) >= 16),
    dane TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(dane)),
    utworzono_ts TEXT NOT NULL,
    ostatnia_aktywnosc_ts TEXT NOT NULL,
    wygasa_ts TEXT NOT NULL
);
CREATE INDEX sesja_konto ON sesja (konto_id);
CREATE TABLE kod_zapasowy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    konto_id INTEGER NOT NULL REFERENCES konto (id),
    skrot TEXT NOT NULL,
    uzyto_ts TEXT
);
CREATE TABLE link_rejestracji (
    skrot TEXT PRIMARY KEY,
    konto_id INTEGER NOT NULL REFERENCES konto (id),
    wygasa_ts TEXT NOT NULL,
    uzyto_ts TEXT
);
CREATE TABLE dziennik_logowan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    login TEXT NOT NULL,
    adres TEXT NOT NULL,
    wynik TEXT NOT NULL CHECK (wynik IN ('sukces', 'odmowa', 'blokada')),
    powod TEXT NOT NULL DEFAULT '',
    klucz_adresu TEXT NOT NULL DEFAULT '',
    etap TEXT NOT NULL DEFAULT 'haslo'
        CHECK (etap IN ('haslo', 'drugi_skladnik', 'rejestracja', 'wylogowanie', 'serwis')),
    powtorzen INTEGER NOT NULL DEFAULT 0 CHECK (powtorzen >= 0)
);
CREATE INDEX dziennik_logowan_adres ON dziennik_logowan (klucz_adresu, ts);
CREATE INDEX dziennik_bledy_hasla ON dziennik_logowan (klucz_adresu, ts)
    WHERE etap IN ('haslo', 'rejestracja') AND wynik = 'odmowa' AND powod IN ('zle_haslo', 'proba_hasla');
CREATE INDEX dziennik_sukces_adresu ON dziennik_logowan (klucz_adresu, ts)
    WHERE wynik = 'sukces' AND etap = 'drugi_skladnik';
CREATE INDEX dziennik_dlawienie ON dziennik_logowan (klucz_adresu, ts) WHERE powod = 'dlawienie';
"""


@dataclass(frozen=True, slots=True)
class Konto:
    id: int
    login: str
    haslo_hash: str
    #: Zapis `chwila_utc`; porównanie napisów porządkuje chwile.
    zablokowane_do: str | None
    bledy_drugiego: int


@dataclass(frozen=True, slots=True)
class DrugiSkladnik:
    id: int
    rodzaj: str
    dane: str


@dataclass(frozen=True, slots=True)
class Sesja:
    skrot_tokenu: str
    konto_id: int
    stan: str
    entity_id: str
    csrf: str
    utworzono_ts: str
    ostatnia_aktywnosc_ts: str
    wygasa_ts: str


def otworz(sciezka: Path) -> sqlite3.Connection:
    """Otwiera `web.db`. Pusty plik dostaje schemat wersji 3; inna wersja to odmowa,
    bo układ zmienia się tylko przez migrację obu programów, nie po cichu."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(sciezka, isolation_level=None)
    conn.execute("PRAGMA busy_timeout = 5000")
    wersja = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if wersja == 0:
        conn.executescript(f"BEGIN;\n{SCHEMAT}\nPRAGMA user_version = {WERSJA_SCHEMATU};\nCOMMIT;")
    elif wersja != WERSJA_SCHEMATU:
        conn.close()
        raise ValueError(f"web.db ma wersję {wersja}, a program zna {WERSJA_SCHEMATU}: odmowa otwarcia.")
    return conn


#: Połączenie z `web.db`. Warstwa strony nazywa typ przez ten alias i sama nie importuje `sqlite3`.
Polaczenie = sqlite3.Connection


@contextmanager
def otwarta(sciezka: Path) -> Iterator[Polaczenie]:
    """Połączenie z `web.db` na czas bloku. Zamyka je także po wyjątku."""
    conn = otworz(sciezka)
    try:
        yield conn
    finally:
        conn.close()


def zaloz_konto(conn: sqlite3.Connection, login: str, haslo_hash: str, *, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO konto (login, haslo_hash, utworzono_ts) VALUES (?, ?, ?)",
        (login, haslo_hash, chwila_utc(teraz)),
    )
    if kursor.lastrowid is None:
        raise ValueError("SQLite nie zwrócił identyfikatora nowego konta.")
    return int(kursor.lastrowid)


def konto_po_loginie(conn: sqlite3.Connection, login: str) -> Konto | None:
    wiersz = conn.execute(
        "SELECT id, login, haslo_hash, zablokowane_do, bledy_drugiego FROM konto WHERE login = ?",
        (login,),
    ).fetchone()
    return None if wiersz is None else Konto(*wiersz)


def konto_po_id(conn: sqlite3.Connection, konto_id: int) -> Konto | None:
    wiersz = conn.execute(
        "SELECT id, login, haslo_hash, zablokowane_do, bledy_drugiego FROM konto WHERE id = ?",
        (konto_id,),
    ).fetchone()
    return None if wiersz is None else Konto(*wiersz)


def ustaw_blokade(conn: sqlite3.Connection, konto_id: int, *, zablokowane_do: str | None, bledy: int) -> None:
    conn.execute(
        "UPDATE konto SET zablokowane_do = ?, bledy_drugiego = ? WHERE id = ?",
        (zablokowane_do, bledy, konto_id),
    )


def dodaj_drugi_skladnik(
    conn: sqlite3.Connection, konto_id: int, rodzaj: str, dane: Mapping[str, object], *, teraz: datetime
) -> int:
    kursor = conn.execute(
        "INSERT INTO drugi_skladnik (konto_id, rodzaj, dane, utworzono_ts) VALUES (?, ?, ?, ?)",
        (konto_id, rodzaj, json.dumps(dict(dane), sort_keys=True), chwila_utc(teraz)),
    )
    if kursor.lastrowid is None:
        raise ValueError("SQLite nie zwrócił identyfikatora składnika.")
    return int(kursor.lastrowid)


def drugi_skladnik_totp(conn: sqlite3.Connection, konto_id: int) -> DrugiSkladnik | None:
    wiersz = conn.execute(
        "SELECT id, rodzaj, dane FROM drugi_skladnik WHERE konto_id = ? AND rodzaj = 'totp' ORDER BY id DESC LIMIT 1",
        (konto_id,),
    ).fetchone()
    return None if wiersz is None else DrugiSkladnik(*wiersz)


def ustaw_dane_skladnika(conn: sqlite3.Connection, skladnik_id: int, dane: Mapping[str, object]) -> None:
    conn.execute(
        "UPDATE drugi_skladnik SET dane = ? WHERE id = ?",
        (json.dumps(dict(dane), sort_keys=True), skladnik_id),
    )


def zapisz_sesje(
    conn: sqlite3.Connection,
    *,
    skrot: str,
    konto_id: int,
    stan: str,
    entity_id: str,
    csrf: str,
    teraz: datetime,
    wygasa: datetime,
) -> None:
    ts = chwila_utc(teraz)
    conn.execute(
        "INSERT INTO sesja (skrot_tokenu, konto_id, stan, entity_id, csrf, dane, utworzono_ts, "
        "ostatnia_aktywnosc_ts, wygasa_ts) VALUES (?, ?, ?, ?, ?, '{}', ?, ?, ?)",
        (skrot, konto_id, stan, entity_id, csrf, ts, ts, chwila_utc(wygasa)),
    )


def sesja_po_skrocie(conn: sqlite3.Connection, skrot: str) -> Sesja | None:
    wiersz = conn.execute(
        "SELECT skrot_tokenu, konto_id, stan, entity_id, csrf, utworzono_ts, ostatnia_aktywnosc_ts, wygasa_ts "
        "FROM sesja WHERE skrot_tokenu = ?",
        (skrot,),
    ).fetchone()
    return None if wiersz is None else Sesja(*wiersz)


def przedluz_sesje(conn: sqlite3.Connection, skrot: str, *, teraz: datetime) -> None:
    conn.execute("UPDATE sesja SET ostatnia_aktywnosc_ts = ? WHERE skrot_tokenu = ?", (chwila_utc(teraz), skrot))


def ustaw_firme_sesji(conn: sqlite3.Connection, skrot: str, firma_id: str, csrf: str) -> bool:
    """Wiąże sesję z firmą i zapisuje nowy token CSRF, bo token jest związany z firmą."""
    return (
        conn.execute(
            "UPDATE sesja SET entity_id = ?, csrf = ? WHERE skrot_tokenu = ?",
            (firma_id, csrf, skrot),
        ).rowcount
        == 1
    )


def zmien_dane_sesji(conn: sqlite3.Connection, skrot: str, dane: Mapping[str, object]) -> bool:
    return (
        conn.execute("UPDATE sesja SET dane = ? WHERE skrot_tokenu = ?", (json.dumps(dict(dane), sort_keys=True), skrot)).rowcount
        == 1
    )


def usun_sesje(conn: sqlite3.Connection, skrot: str) -> bool:
    return conn.execute("DELETE FROM sesja WHERE skrot_tokenu = ?", (skrot,)).rowcount == 1


def usun_sesje_konta(conn: sqlite3.Connection, konto_id: int, stan: str) -> int:
    return conn.execute("DELETE FROM sesja WHERE konto_id = ? AND stan = ?", (konto_id, stan)).rowcount


def usun_wygasle_sesje(conn: sqlite3.Connection, *, teraz: datetime) -> int:
    return conn.execute("DELETE FROM sesja WHERE wygasa_ts <= ?", (chwila_utc(teraz),)).rowcount


def drugie_skladniki(conn: sqlite3.Connection, konto_id: int) -> tuple[DrugiSkladnik, ...]:
    return tuple(
        DrugiSkladnik(*wiersz)
        for wiersz in conn.execute(
            "SELECT id, rodzaj, dane FROM drugi_skladnik WHERE konto_id = ? ORDER BY id", (konto_id,)
        )
    )


def usun_drugie_skladniki(conn: sqlite3.Connection, konto_id: int) -> int:
    """Reset drugiego składnika: znikają składniki, kody, linki i sesje konta. Zwraca liczbę składników.
    Bez własnego BEGIN, wołający otwiera blok transakcji."""
    usuniete = conn.execute("DELETE FROM drugi_skladnik WHERE konto_id = ?", (konto_id,)).rowcount
    conn.execute("DELETE FROM kod_zapasowy WHERE konto_id = ?", (konto_id,))
    conn.execute("DELETE FROM link_rejestracji WHERE konto_id = ?", (konto_id,))
    conn.execute("DELETE FROM sesja WHERE konto_id = ?", (konto_id,))
    return int(usuniete)


def odblokuj_konto(conn: sqlite3.Connection, konto_id: int) -> None:
    ustaw_blokade(conn, konto_id, zablokowane_do=None, bledy=0)


def zmien_haslo(conn: sqlite3.Connection, konto_id: int, haslo_hash: str) -> int:
    """Nowy skrót hasła. Sesje konta i niezużyte linki rejestracji przestają działać,
    drugie składniki i kody zostają. Zwraca liczbę usuniętych sesji."""
    conn.execute("UPDATE konto SET haslo_hash = ? WHERE id = ?", (haslo_hash, konto_id))
    usuniete = conn.execute("DELETE FROM sesja WHERE konto_id = ?", (konto_id,)).rowcount
    conn.execute("DELETE FROM link_rejestracji WHERE konto_id = ? AND uzyto_ts IS NULL", (konto_id,))
    return int(usuniete)


def zapisz_link_rejestracji(conn: sqlite3.Connection, konto_id: int, skrot: str, *, wygasa: datetime) -> None:
    conn.execute(
        "INSERT INTO link_rejestracji (skrot, konto_id, wygasa_ts) VALUES (?, ?, ?)",
        (skrot, konto_id, chwila_utc(wygasa)),
    )


def link_rejestracji_wazny(conn: sqlite3.Connection, skrot: str, *, teraz: datetime) -> bool:
    """Czy link da się jeszcze użyć. Nie zużywa go."""
    return (
        conn.execute(
            "SELECT 1 FROM link_rejestracji WHERE skrot = ? AND uzyto_ts IS NULL AND wygasa_ts > ?",
            (skrot, chwila_utc(teraz)),
        ).fetchone()
        is not None
    )


def zuzyj_link_rejestracji(conn: sqlite3.Connection, skrot: str, konto_id: int, *, teraz: datetime) -> bool:
    """Zużywa link jednym zapisem. `False`, gdy link nie istnieje, wygasł albo już był użyty."""
    return (
        conn.execute(
            "UPDATE link_rejestracji SET uzyto_ts = ? WHERE skrot = ? AND konto_id = ? "
            "AND uzyto_ts IS NULL AND wygasa_ts > ?",
            (chwila_utc(teraz), skrot, konto_id, chwila_utc(teraz)),
        ).rowcount
        == 1
    )


def dane_sesji(conn: sqlite3.Connection, skrot: str) -> dict[str, object]:
    """Dane oczekujące na etap sesji (np. pending TOTP, kody do pokazania). Pusty słownik, gdy sesji nie ma."""
    wiersz = conn.execute("SELECT dane FROM sesja WHERE skrot_tokenu = ?", (skrot,)).fetchone()
    if wiersz is None:
        return {}
    surowe = json.loads(wiersz[0])
    if not isinstance(surowe, dict):
        raise ValueError("Dane sesji w bazie nie są obiektem.")
    return {str(klucz): wartosc for klucz, wartosc in surowe.items()}


def niezuzyte_kody_zapasowe(conn: sqlite3.Connection, konto_id: int) -> tuple[tuple[int, str], ...]:
    return tuple(
        (int(wiersz[0]), str(wiersz[1]))
        for wiersz in conn.execute(
            "SELECT id, skrot FROM kod_zapasowy WHERE konto_id = ? AND uzyto_ts IS NULL ORDER BY id", (konto_id,)
        )
    )


def zapisz_kody_zapasowe(conn: sqlite3.Connection, konto_id: int, skroty: tuple[str, ...]) -> None:
    """Nowy komplet kodów zastępuje poprzedni, bo stare przestają działać. Bez własnego BEGIN,
    wołający otwiera blok transakcji."""
    conn.execute("DELETE FROM kod_zapasowy WHERE konto_id = ?", (konto_id,))
    conn.executemany("INSERT INTO kod_zapasowy (konto_id, skrot) VALUES (?, ?)", [(konto_id, s) for s in skroty])


def zuzyj_kod_zapasowy(conn: sqlite3.Connection, kod_id: int, *, teraz: datetime) -> bool:
    """`False`, gdy kod zużyło już inne żądanie."""
    return (
        conn.execute(
            "UPDATE kod_zapasowy SET uzyto_ts = ? WHERE id = ? AND uzyto_ts IS NULL", (chwila_utc(teraz), kod_id)
        ).rowcount
        == 1
    )


def zapisz_logowanie(
    conn: sqlite3.Connection,
    *,
    teraz: datetime,
    login: str,
    adres: str,
    klucz_adresu: str,
    etap: str,
    wynik: str,
    powod: str,
) -> None:
    conn.execute(
        "INSERT INTO dziennik_logowan (ts, login, adres, klucz_adresu, etap, wynik, powod) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chwila_utc(teraz), login[:128], adres, klucz_adresu, etap, wynik, powod),
    )


def bledy_hasla_adresu(conn: sqlite3.Connection, klucz_adresu: str, *, od: datetime) -> list[str]:
    """Chwile błędnych haseł z tego klucza adresu, najstarsze pierwsze."""
    wiersze = conn.execute(
        "SELECT ts FROM dziennik_logowan WHERE klucz_adresu = ? AND etap = 'haslo' "
        "AND wynik = 'odmowa' AND powod = 'zle_haslo' AND ts > ? ORDER BY ts",
        (klucz_adresu, chwila_utc(od)),
    ).fetchall()
    return [str(wiersz[0]) for wiersz in wiersze]

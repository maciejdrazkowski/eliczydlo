"""SQL pliku `web.db`: konta, drugie składniki, sesje i dziennik logowań.

Plik jest wspólny z dotychczasowym programem, więc układ wersji 3 (`PRAGMA user_version`)
zostaje bez zmian, razem z tabelą `token_operacji`, której stary program wymaga. Zapisy tu nie
otwierają własnej transakcji: transakcję składa wołający (`silnik.transakcja`), bo rejestracja
zapisuje składnik, kody i sesję jednym blokiem. Wyjątkiem są funkcje, które muszą być atomowe z
licznikiem prób: pobranie i rezerwacja prób (`pobierz_probe_drugiego`, `zarezerwuj_probe_hasla`) oraz
zużycie drugiego składnika (`zuzyj_drugi_skladnik`). Otwierają własny blok `transakcja`, który przy
wywołaniu w bloku wołającego staje się savepointem.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.transakcja import transakcja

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
CREATE TABLE token_operacji (
    token TEXT PRIMARY KEY CHECK (length(token) >= 16),
    stan TEXT NOT NULL CHECK (stan IN ('w_toku', 'zakonczony')),
    wynik TEXT CHECK (wynik IS NULL OR json_valid(wynik)),
    zarezerwowano_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    zakonczono_ts TEXT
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


def _zaloz_plik_dla_grupy(sciezka: Path) -> None:
    """Zakłada pusty `web.db` z prawem zapisu dla grupy: 0660 przed umaską.

    SQLite sam zakłada plik jako 0644 przed umaską, a usługa strony działa z `UMask=0007`, więc
    wyszłoby 0640 i `konto-zaloz` (inny użytkownik, ta sama grupa) nie mogłoby pisać. Pliki `-wal`
    i `-shm` dziedziczą prawa bazy, więc wystarczy ustawić je tutaj. Istniejącego pliku nie rusza."""
    try:
        deskryptor = os.open(sciezka, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
    except FileExistsError:
        return
    os.close(deskryptor)


def otworz(sciezka: Path) -> sqlite3.Connection:
    """Otwiera `web.db`. Pusty plik dostaje schemat wersji 3 w bloku `BEGIN IMMEDIATE`, a wersję
    sprawdza się dopiero pod blokadą, żeby dwa równoległe otwarcia nie zakładały schematu dwa razy.
    Inna wersja to odmowa, bo układ zmienia się tylko przez migrację obu programów, nie po cichu."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    _zaloz_plik_dla_grupy(sciezka)
    conn = sqlite3.connect(sciezka, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("BEGIN IMMEDIATE")
        try:
            wersja = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if wersja == 0:
                for instrukcja in SCHEMAT.split(";"):
                    if instrukcja.strip():
                        conn.execute(instrukcja)
                conn.execute(f"PRAGMA user_version = {WERSJA_SCHEMATU}")
            elif wersja != WERSJA_SCHEMATU:
                raise ValueError(f"web.db ma wersję {wersja}, a program zna {WERSJA_SCHEMATU}: odmowa otwarcia.")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    except BaseException:
        conn.close()
        raise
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


def zmien_dane_skladnika(
    conn: sqlite3.Connection, skladnik_id: int, dane: Mapping[str, object], *, poprzednie: str
) -> bool:
    """Podmiana danych składnika pod warunkiem, że w bazie wciąż są `poprzednie` (tekst z odczytu).
    Dwa równoległe żądania z tym samym kodem TOTP nie przejdą oba: `False`, gdy ktoś był pierwszy."""
    return (
        conn.execute(
            "UPDATE drugi_skladnik SET dane = ? WHERE id = ? AND dane = ?",
            (json.dumps(dict(dane), sort_keys=True), skladnik_id, poprzednie),
        ).rowcount
        == 1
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


def odblokuj_konto(conn: sqlite3.Connection, konto_id: int) -> int:
    """Zdejmuje blokadę i zeruje licznik błędnych drugich składników, a sesje konta zamyka.
    Zwraca liczbę zamkniętych sesji. Bez własnego BEGIN, wołający otwiera blok transakcji."""
    ustaw_blokade(conn, konto_id, zablokowane_do=None, bledy=0)
    return int(conn.execute("DELETE FROM sesja WHERE konto_id = ?", (konto_id,)).rowcount)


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
) -> int:
    """Wpis w dzienniku logowań. Zwraca jego numer, bo próba hasła jest rozstrzygana osobnym zapisem."""
    kursor = conn.execute(
        "INSERT INTO dziennik_logowan (ts, login, adres, klucz_adresu, etap, wynik, powod) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chwila_utc(teraz), login[:128], adres, klucz_adresu, etap, wynik, powod),
    )
    if kursor.lastrowid is None:
        raise ValueError("SQLite nie zwrócił identyfikatora wpisu logowania.")
    return int(kursor.lastrowid)


#: Powód wpisu próby hasła, która jeszcze trwa (hasło nie sprawdzone). Liczy się jak błędne hasło,
#: dopóki `zakoncz_probe_hasla` nie wpisze wyniku. Próba przerwana w połowie (padł proces) zostaje błędem.
PROBA_HASLA = "proba_hasla"

#: Warunki dławienia. Muszą być dosłownie warunkami indeksów częściowych (`dziennik_bledy_hasla`,
#: `dziennik_sukces_adresu`) i zawierać literały, nie `?`: planista dowodzi warunku indeksu tylko z literałów.
_WARUNEK_BLEDOW_HASLA = (
    "etap IN ('haslo', 'rejestracja') AND wynik = 'odmowa' AND powod IN ('zle_haslo', 'proba_hasla')"
)
_WARUNEK_SUKCESU_ADRESU = "wynik = 'sukces' AND etap = 'drugi_skladnik'"
assert f"'{PROBA_HASLA}'" in _WARUNEK_BLEDOW_HASLA

#: Ostatni udany drugi składnik z klucza adresu po `ts > ?`. Sukces starszy niż okno nie przesuwa
#: początku liczenia błędów, a ograniczenie od dołu pozwala zejść po indeksie.
_SQL_SUKCES_ADRESU = (
    "SELECT max(ts) FROM dziennik_logowan WHERE klucz_adresu = ? "
    f"AND {_WARUNEK_SUKCESU_ADRESU} AND ts > ?"
)
_SQL_BLEDY_HASLA = (
    "SELECT ts FROM dziennik_logowan WHERE klucz_adresu = ? "
    f"AND {_WARUNEK_BLEDOW_HASLA} AND ts > ? ORDER BY ts"
)
#: Literał `'dlawienie'` to warunek indeksu częściowego `dziennik_dlawienie`.
_SQL_DLAWIENIE_WPIS = (
    "SELECT id FROM dziennik_logowan WHERE klucz_adresu = ? AND powod = 'dlawienie' "
    "AND ts > ? ORDER BY ts DESC LIMIT 1"
)

#: Co najwyżej jeden wpis `dlawienie` na klucz adresu w tym oknie. Kolejne dławione żądania zwiększają
#: `powtorzen` tego wpisu, bo dziennik nie ma rośnieć o wiersz na każde żądanie.
OKNO_WPISU_DLAWIENIA = timedelta(minutes=1)

#: Warunek „konto nie jest zablokowane w chwili `?`” (blokada minęła albo jej nie ma).
_NIEZABLOKOWANE = "(zablokowane_do IS NULL OR zablokowane_do <= ?)"


def _z_chwili(tekst: str) -> datetime:
    return datetime.strptime(tekst, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def bledne_hasla_adresu(conn: sqlite3.Connection, klucz_adresu: str, od: datetime) -> list[datetime]:
    """Chwile błędnych haseł z tego klucza adresu od `od` i od ostatniego udanego drugiego składnika
    z niego (sukces zeruje dławienie), najstarsze pierwsze. Liczą się hasła przy logowaniu i przy linku
    rejestracji, także próby w toku. Wpisy dławienia się nie liczą: odmowa bez sprawdzenia hasła nie
    jest kolejnym błędem."""
    od_ts = chwila_utc(od)
    sukces = conn.execute(_SQL_SUKCES_ADRESU, (klucz_adresu, od_ts)).fetchone()[0]
    if sukces is not None:
        od_ts = str(sukces)
    return [_z_chwili(str(wiersz[0])) for wiersz in conn.execute(_SQL_BLEDY_HASLA, (klucz_adresu, od_ts))]


def zarezerwuj_probe_hasla(
    conn: sqlite3.Connection,
    *,
    teraz: datetime,
    okno_od: datetime,
    login: str,
    adres: str,
    klucz_adresu: str,
    etap: str,
    dlawiony_do: Callable[[list[datetime]], datetime | None],
) -> tuple[int, datetime | None]:
    """Próba hasła pobrana PRZED sprawdzeniem hasła, w jednej transakcji: błędy klucza adresu idą do
    `dlawiony_do`, a wpis w dzienniku powstaje w tej samej transakcji: `dlawienie`, gdy adres czeka, albo
    `PROBA_HASLA`, liczony od razu jak błąd. Równoległa seria z jednego adresu nie sprawdzi więc
    więcej haseł, niż dławienie przepuszcza.

    Dławione żądania nie sprawdzają hasła, więc się zwijają: gdy klucz adresu ma już wpis `dlawienie`
    z ostatniej minuty, rośnie jego `powtorzen`, a nowego wiersza nie ma.

    Zwraca (numer wpisu, do kiedy adres czeka). `None` w drugim polu: wolno sprawdzić hasło, a wynik
    wpisuje `zakoncz_probe_hasla`."""
    with transakcja(conn):
        do = dlawiony_do(bledne_hasla_adresu(conn, klucz_adresu, okno_od))
        wpis = _zwin_dlawienie(conn, klucz_adresu, teraz) if do is not None else 0
        if not wpis:
            wpis = zapisz_logowanie(
                conn,
                teraz=teraz,
                login=login,
                adres=adres,
                klucz_adresu=klucz_adresu,
                etap=etap,
                wynik="odmowa",
                powod="dlawienie" if do is not None else PROBA_HASLA,
            )
    return wpis, do


def _zwin_dlawienie(conn: sqlite3.Connection, klucz_adresu: str, teraz: datetime) -> int:
    """Numer wpisu `dlawienie` tego klucza adresu z ostatniej minuty po zwiększeniu jego `powtorzen`;
    0, gdy takiego wpisu nie ma."""
    wiersz = conn.execute(
        _SQL_DLAWIENIE_WPIS, (klucz_adresu, chwila_utc(teraz - OKNO_WPISU_DLAWIENIA))
    ).fetchone()
    if wiersz is None:
        return 0
    conn.execute("UPDATE dziennik_logowan SET powtorzen = powtorzen + 1 WHERE id = ?", (wiersz[0],))
    return int(wiersz[0])


def zakoncz_probe_hasla(conn: sqlite3.Connection, wpis_id: int, *, wynik: str, powod: str) -> None:
    """Wynik sprawdzenia hasła w wpisie z `zarezerwuj_probe_hasla`."""
    zmienione = conn.execute(
        "UPDATE dziennik_logowan SET wynik = ?, powod = ? WHERE id = ? AND powod = ?",
        (wynik, powod, wpis_id, PROBA_HASLA),
    ).rowcount
    if zmienione != 1:
        raise ValueError(f"Wpis logowania nr {wpis_id} nie jest próbą hasła w toku.")


def pobierz_probe_drugiego(
    conn: sqlite3.Connection,
    konto_id: int,
    *,
    teraz: datetime,
    limit: int,
    czas_blokady: timedelta,
    zawieszona_po: timedelta,
) -> int | None:
    """Pobiera próbę drugiego składnika PRZED weryfikacją jednym `UPDATE ... RETURNING`, który sprawdza
    blokadę i limit i zwiększa licznik. Zwraca numer próby (od 1 do `limit`) albo `None`, gdy konto jest zablokowane
    albo limit pobrały próby, które jeszcze trwają.

    Licznik rośnie, zanim cokolwiek zostanie zweryfikowane, więc równoległe żądania nie zweryfikują więcej niż
    `limit` składników na okres blokady. Próba, po której padł proces, zostawiłaby licznik na limicie bez
    blokady na zawsze. Dlatego przed pobraniem licznik na limicie bez blokady i ostatnia próba starsza niż
    `zawieszona_po` to zwykła blokada na `czas_blokady`."""
    with transakcja(conn):
        zablokuj_po_bledach(
            conn,
            konto_id,
            do=teraz + czas_blokady,
            limit=limit,
            ostatnia_proba_przed=teraz - zawieszona_po,
        )
        wiersze = conn.execute(
            "UPDATE konto SET bledy_drugiego = bledy_drugiego + 1, proba_ts = ? "
            f"WHERE id = ? AND {_NIEZABLOKOWANE} AND bledy_drugiego < ? RETURNING bledy_drugiego",
            (chwila_utc(teraz), konto_id, chwila_utc(teraz), limit),
        ).fetchall()
    return int(wiersze[0][0]) if wiersze else None


#: Wyniki `zuzyj_drugi_skladnik`. `ZUZYTO`: składnik zużyty, licznik od zera, sukces.
#: `ZABLOKOWANE`: składnik zużyty, ale konto jest zablokowane, więc sukcesu nie uznajemy.
#: `PRZEGRANY`: składnik zmienił się wcześniej (równoległe żądanie go zużyło), nic nie zapisano.
ZUZYTO = "zuzyto"
ZABLOKOWANE = "zablokowane"
PRZEGRANY = "przegrany"


def zuzyj_drugi_skladnik(
    conn: sqlite3.Connection, konto_id: int, zuzycie: Callable[[], bool], *, teraz: datetime
) -> str:
    """Zużycie zweryfikowanego drugiego składnika: zapis składnika (`zuzycie`, np. `zmien_dane_skladnika`
    albo `zuzyj_kod_zapasowy`) i wyzerowanie licznika prób w jednym bloku `transakcja`.

    Przegrany wyścigu, który zobaczy zapis składnika, widzi już licznik od zera, więc nie zablokuje konta
    dobrym kodem. Gdy `zuzycie` zwróci `False`, składnik już zmienił się wcześniej i nic nie jest zapisywane.

    Składnik zostaje zużyty także przy blokadzie: zweryfikowany kod nie może działać drugi raz po jej
    wygaśnięciu albo odblokowaniu, a klucz passkey musi zapisać nowy licznik podpisu. Licznik przy
    blokadzie zostaje bez zmian, bo blokada już jest w bazie. Oba zapisy idą w jednym commicie, więc
    nie ma stanu pośredniego."""
    with transakcja(conn):
        if not zuzycie():
            return PRZEGRANY
        odblokowano = (
            conn.execute(
                f"UPDATE konto SET bledy_drugiego = 0 WHERE id = ? AND {_NIEZABLOKOWANE}",
                (konto_id, chwila_utc(teraz)),
            ).rowcount
            == 1
        )
    return ZUZYTO if odblokowano else ZABLOKOWANE


def zablokuj_po_bledach(
    conn: sqlite3.Connection,
    konto_id: int,
    *,
    do: datetime,
    limit: int,
    ostatnia_proba_przed: datetime | None = None,
) -> bool:
    """Twarda blokada do chwili `do` (licznik od zera, sesje konta usunięte), gdy licznik doszedł do `limit`.
    `False`, gdy nie doszedł albo zdążył go wyzerować sukces lub inna blokada.

    `ostatnia_proba_przed` (rozliczenie próby zawieszonej): blokuje tylko, gdy ostatnia pobrana próba jest
    starsza niż ta chwila, więc próby trwające teraz nie są przedwcześnie rozliczane."""
    warunek = ""
    parametry: tuple[object, ...] = (chwila_utc(do), konto_id, limit)
    if ostatnia_proba_przed is not None:
        warunek = " AND (proba_ts IS NULL OR proba_ts < ?)"
        parametry = (*parametry, chwila_utc(ostatnia_proba_przed))
    with transakcja(conn):
        zablokowano = (
            conn.execute(
                "UPDATE konto SET zablokowane_do = ?, bledy_drugiego = 0 "
                f"WHERE id = ? AND bledy_drugiego >= ?{warunek}",
                parametry,
            ).rowcount
            == 1
        )
        if zablokowano:
            conn.execute("DELETE FROM sesja WHERE konto_id = ?", (konto_id,))
    return zablokowano

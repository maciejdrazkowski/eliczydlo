
"""`web.db`: schemat i jednorazowe tokeny operacji lokalnych.

Operacja lokalna (księgowanie, zamknięcie, wydruk) idzie w procesie
strony synchronicznie. Drugi POST z tym samym tokenem ma dostać wynik
pierwszego, nie wykonać operacji drugi raz. Stąd dwa kroki:

1. `zarezerwuj_token` w `BEGIN IMMEDIATE` wstawia token w stanie
   `w_toku` albo zwraca to, co już o nim wiadomo;
2. po operacji `zakoncz_token` zapisuje jej wynik (także odmowę), żeby
   powtórka dostała to samo.

Token `w_toku` przy powtórce znaczy „pierwszy POST jeszcze trwa albo
proces padł w trakcie”. Strona pokazuje wtedy stan, a nie wykonuje
operacji drugi raz. Rozstrzyga człowiek, bo skutek pierwszej próby
widać w bazie księgowej.

Klucz rezerwacji to `operacja:token`, a przy danych formularza `operacja:token:skrót` (`web.operacje`).
Inne dane z tym samym tokenem czekają, gdy próba z tej rodziny trwa albo skończyła się niepewnie
(znacznik `niepewny` w wyniku).

Operacje sieciowe nie używają tych tokenów: idempotencję daje im
`UNIQUE(token_operacji)` w `kolejka_zadan` (`uslugi.kolejka.zlec`).

Obecnie (schemat 2) tu żyją też konto, drugie składniki (TOTP,
passkey), kody zapasowe, jednorazowe linki rejestracji, sesje strony i
dziennik logowań. Moduł tylko PRZECHOWUJE: o tym, czy hasło jest dobre,
czy adres jest dławiony i kiedy sesja wygasa, rozstrzyga
`eliczydlo.web.auth`. Znaczniki czasu podaje wywołujący (`ts(teraz)`),
nie SQLite: testy wygaśnięcia sesji i blokady przesuwają zegar.
"""

from __future__ import annotations

from eliczydlo.bledy import KontoError
from eliczydlo.core.transakcja import transakcja

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

#: Wersja schematu w `PRAGMA user_version`. Nowa wersja = nowy blok w
#: `_MIGRACJE`, nigdy zmiana istniejącego.
WERSJA_SCHEMATU = 3

_MIGRACJE: dict[int, str] = {
    1: """
    CREATE TABLE konto (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        login TEXT NOT NULL UNIQUE CHECK (length(login) > 0),
        haslo_hash TEXT NOT NULL,
        zablokowane_do TEXT,
        utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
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
        entity_id TEXT NOT NULL,
        utworzono_ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        wygasa_ts TEXT NOT NULL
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
        powod TEXT NOT NULL DEFAULT ''
    );
    """,
    # c: logowanie. `sesja` ze schematu 1 nie miała stanu, CSRF ani
    # czasu ostatniej aktywności, a sesje są ulotne (żadna nie przeżywa
    # restartu z innym kluczem sesji), więc tabela jest zakładana od nowa.
    2: """
    ALTER TABLE konto ADD COLUMN bledy_drugiego INTEGER NOT NULL DEFAULT 0
        CHECK (bledy_drugiego >= 0);
    DROP TABLE sesja;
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
    ALTER TABLE dziennik_logowan ADD COLUMN klucz_adresu TEXT NOT NULL DEFAULT '';
    ALTER TABLE dziennik_logowan ADD COLUMN etap TEXT NOT NULL DEFAULT 'haslo'
        CHECK (etap IN ('haslo', 'drugi_skladnik', 'rejestracja', 'wylogowanie', 'serwis'));
    CREATE INDEX dziennik_logowan_adres ON dziennik_logowan (klucz_adresu, ts)
    """,
    # Zapytania
    # dławienia chodzą w `BEGIN IMMEDIATE` i skanowały cały dziennik klucza
    # adresu (90 ms przy 100 tys. wierszy, 364 ms przy 400 tys.), a pod
    # `busy_timeout` 5 s równoległe logowania dawały `database is locked`.
    # Indeksy częściowe z LITERAŁAMI: zapytanie z `?` w miejsce literału
    # nie dowodzi warunku indeksu, więc go nie użyje (patrz `_WARUNEK_*`).
    # `proba_ts` — chwila ostatniej pobranej próby drugiego składnika
    # (próba, po której padł proces, zostawia licznik bez blokady).
    # `powtorzen` — ile dławionych żądań zwinięto w tym wpisie `dlawienie`.
    3: """
    ALTER TABLE konto ADD COLUMN proba_ts TEXT;
    ALTER TABLE dziennik_logowan ADD COLUMN powtorzen INTEGER NOT NULL DEFAULT 0
        CHECK (powtorzen >= 0);
    CREATE INDEX dziennik_bledy_hasla ON dziennik_logowan (klucz_adresu, ts) WHERE etap IN ('haslo', 'rejestracja') AND wynik = 'odmowa' AND powod IN ('zle_haslo', 'proba_hasla');
    CREATE INDEX dziennik_sukces_adresu ON dziennik_logowan (klucz_adresu, ts) WHERE wynik = 'sukces' AND etap = 'drugi_skladnik';
    CREATE INDEX dziennik_dlawienie ON dziennik_logowan (klucz_adresu, ts) WHERE powod = 'dlawienie'
    """,
}

#: Etapy w dzienniku logowań: hasło, drugi składnik, rejestracja drugiego
#: składnika jednorazowym linkiem, wylogowanie i czynność serwisowa z CLI
#: (`konto-zaloz`, `konto-odblokuj`, `konto-resetuj-2fa`, `konto-zmien-haslo`).
EtapLogowania = Literal["haslo", "drugi_skladnik", "rejestracja", "wylogowanie", "serwis"]
WynikLogowania = Literal["sukces", "odmowa", "blokada"]
StanSesji = Literal["drugi_skladnik", "rejestracja", "zalogowana"]
RodzajSkladnika = Literal["totp", "webauthn"]


def ts(chwila: datetime) -> str:
    """Znacznik czasu w formacie kolumn schematu (UTC, milisekundy, `Z`).
    Ten sam format co `strftime('%Y-%m-%dT%H:%M:%fZ', 'now')`, więc
    porównanie napisów porządkuje chwile."""
    if chwila.tzinfo is None:
        raise KontoError("Znacznik czasu bez strefy — magazyn przyjmuje tylko czas świadomy strefy.", kod="konto.magazyn")
    utc = chwila.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def z_ts(tekst: str) -> datetime:
    return datetime.strptime(tekst, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def _zaloz_plik_dla_grupy(sciezka: Path) -> None:
    """Zakłada pusty plik `web.db` z prawem zapisu dla grupy (0660 przed umaską).

    SQLite sam zakłada bazę z `0644 & ~umask`, czyli na serwerze `0640`:
    plik założony przez usługę strony (`eliczydlo-web`) był wtedy tylko do
    odczytu dla `eliczydlo web konto-zaloz` (użytkownik `eliczydlo`, ta
    sama grupa) — „attempt to write a readonly database”.
    `-wal` i `-shm` SQLite zakłada z prawami pliku bazy, więc wystarczy to
    jedno miejsce. Istniejącego pliku nie rusza."""
    try:
        deskryptor = os.open(sciezka, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
    except FileExistsError:
        return
    os.close(deskryptor)


def otworz(sciezka: Path) -> sqlite3.Connection:
    """Otwiera `web.db` i dociąga schemat do `WERSJA_SCHEMATU`.

    Plik nowszy niż program to odmowa (ten sam powód co w bazie
    księgowej: stary program nie zna nowych tabel)."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    _zaloz_plik_dla_grupy(sciezka)
    conn = sqlite3.connect(sciezka, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        wersja = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if wersja > WERSJA_SCHEMATU:
            raise KontoError(
                f"web.db ma schemat w wersji {wersja}, a program zna najwyżej "
                f"{WERSJA_SCHEMATU}. Zaktualizuj program zamiast cofać plik.", kod="konto.magazyn"
            )
        for numer in range(wersja + 1, WERSJA_SCHEMATU + 1):
            conn.execute("BEGIN IMMEDIATE")
            try:
                for instrukcja in _MIGRACJE[numer].split(";"):
                    if instrukcja.strip():
                        conn.execute(instrukcja)
                conn.execute(f"PRAGMA user_version = {numer}")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
    except BaseException:
        conn.close()
        raise
    return conn


@dataclass(frozen=True)
class StanTokenu:
    """`nowy` — wolno wykonać operację; `w_toku` — pierwszy POST trwa albo
    padł; `zakonczony` — `wynik` pierwszego POST-a do pokazania."""

    stan: Literal["nowy", "w_toku", "zakonczony", "zablokowany"]
    wynik: dict[str, Any] | None = None


def _blokuje(wiersz: tuple[str, str, str | None]) -> bool:
    """Próba z tej samej rodziny, która nie pozwala wykonać innych danych: trwa albo skończyła się
    niepewnie (`niepewny` w zapisanym wyniku). Pewna odmowa i pewny wynik nie blokują."""
    if wiersz[1] == "w_toku":
        return True
    return wiersz[2] is not None and bool(json.loads(wiersz[2]).get("niepewny"))


def zarezerwuj_token(conn: sqlite3.Connection, klucz: str, rodzina: str, *, zastepuje: bool = False) -> StanTokenu:
    """Rezerwuje `klucz`: `operacja:token`, a przy niepustych danych formularza `operacja:token:skrót`.
    `rodzina` to `operacja:token` bez skrótu. Ten sam klucz to powtórka wyniku. Inny klucz z tej
    rodziny to nowy zapis, chyba że któraś próba z rodziny trwa albo skończyła się niepewnie: wtedy
    `zablokowany`, bez wstawiania wiersza.

    `zastepuje` (trasa ustawiająca stan, np. prawo do odliczenia „pełne”, potem „brak”, potem znów „pełne”):
    nowy zapis z rodziny usuwa najpierw zakończone wyniki tej rodziny. Dzięki temu ponowne wysłanie starszego
    klucza po nowszym zapisie to nowy zapis, a nie powtórka starego wyniku. Próby w toku albo niepewne nadal
    blokują, bo wtedy nie ma wstawiania."""
    if len(klucz) < 16:
        raise KontoError("Token operacji jest za krótki (co najmniej 16 znaków).", kod="konto.magazyn")
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Rodzina to przedział kluczy `rodzina:…`. Tokeny mają tylko litery, cyfry, `_` i `-`, więc
        # `:` (0x3A) i `;` (0x3B) ograniczają go dokładnie. Nie wolno tu LIKE: `_` byłoby symbolem wieloznacznym.
        wiersze = conn.execute(
            "SELECT token, stan, wynik FROM token_operacji WHERE token = ? OR (token >= ? AND token < ?)",
            (rodzina, rodzina + ":", rodzina + ";"),
        ).fetchall()
        znany = next((w for w in wiersze if w[0] == klucz), None)
        if znany is not None:
            if znany[1] == "w_toku":
                wynik = StanTokenu("w_toku")
            else:
                wynik = StanTokenu("zakonczony", json.loads(znany[2]))
        elif any(_blokuje(w) for w in wiersze):
            wynik = StanTokenu("zablokowany")
        else:
            if zastepuje:
                # Ten sam przedział kluczy co w SELECT powyżej. Tu żaden wiersz rodziny nie blokuje, więc
                # usunięcie zakończonych wyników nie kasuje czekającej próby.
                conn.execute(
                    "DELETE FROM token_operacji WHERE stan = 'zakonczony' AND (token = ? OR (token >= ? AND token < ?))",
                    (rodzina, rodzina + ":", rodzina + ";"),
                )
            conn.execute("INSERT INTO token_operacji (token, stan) VALUES (?, 'w_toku')", (klucz,))
            wynik = StanTokenu("nowy")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return wynik


def zakoncz_token(conn: sqlite3.Connection, token: str, wynik: dict[str, Any]) -> None:
    """Zapisuje wynik operacji (także odmowę jako `{"blad": …}`). Token,
    który nie był zarezerwowany albo jest już zakończony, to odmowa:
    nadpisanie wyniku kłamałoby o tym, co zrobił pierwszy POST."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        zmienione = conn.execute(
            "UPDATE token_operacji SET stan = 'zakonczony', wynik = ?, "
            "zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE token = ? AND stan = 'w_toku'",
            (json.dumps(wynik, ensure_ascii=False, sort_keys=True), token),
        ).rowcount
        if zmienione != 1:
            raise KontoError(f"Token {token[:8]}… nie czeka na wynik (brak rezerwacji albo już zakończony).", kod="konto.magazyn")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def zwolnij_token(conn: sqlite3.Connection, token: str) -> None:
    """Zwalnia rezerwację `w_toku` po odmowie, która nic nie zmieniła. Poprawione
    ponowne wysłanie z tym samym tokenem wykonuje operację od nowa. Token bez
    rezerwacji `w_toku` to odmowa, jak w `zakoncz_token`."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        zmienione = conn.execute(
            "DELETE FROM token_operacji WHERE token = ? AND stan = 'w_toku'", (token,)
        ).rowcount
        if zmienione != 1:
            raise KontoError(f"Token {token[:8]}… nie czeka na wynik (brak rezerwacji albo już zakończony).", kod="konto.magazyn")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def zapisz_logowanie(
    conn: sqlite3.Connection,
    *,
    teraz: datetime,
    login: str,
    adres: str,
    klucz_adresu: str,
    etap: EtapLogowania,
    wynik: WynikLogowania,
    powod: str,
) -> int:
    """Wpis w dzienniku logowań.

    `adres` to adres klienta z nagłówka `X-Real-IP` (Caddy), a
    `klucz_adresu` to jednostka dławienia: adres IPv4 albo prefiks `/64`
    adresu IPv6 (`web.auth.polityka.klucz_adresu`)."""
    kursor = conn.execute(
        "INSERT INTO dziennik_logowan (ts, login, adres, klucz_adresu, etap, wynik, powod) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ts(teraz), login[:128], adres, klucz_adresu, etap, wynik, powod),
    )
    return int(kursor.lastrowid or 0)


@dataclass(frozen=True)
class WpisLogowania:
    ts: str
    login: str
    adres: str
    klucz_adresu: str
    etap: str
    wynik: str
    powod: str


def dziennik_logowan(conn: sqlite3.Connection) -> list[WpisLogowania]:
    """Cały dziennik w kolejności wpisów (testy, diagnostyka)."""
    return [
        WpisLogowania(*wiersz)
        for wiersz in conn.execute(
            "SELECT ts, login, adres, klucz_adresu, etap, wynik, powod "
            "FROM dziennik_logowan ORDER BY id"
        )
    ]


#: Powód wpisu próby hasła, która jeszcze trwa (hasło nie sprawdzone).
#: Liczy się jak błędne hasło, dopóki `zakoncz_probe_hasla` nie wpisze
#: wyniku; próba przerwana w połowie (padł proces) zostaje błędem.
PROBA_HASLA = "proba_hasla"

#: Warunki zapytań dławienia. MUSZĄ być dosłownie warunkami indeksów
#: częściowych z migracji 3 (`dziennik_bledy_hasla`,
#: `dziennik_sukces_adresu`) i zawierać literały, nie `?`: planista dowodzi
#: warunku indeksu tylko z literałów (`test_konta_magazyn_indeksy.py`).
_WARUNEK_BLEDOW_HASLA = (
    "etap IN ('haslo', 'rejestracja') AND wynik = 'odmowa' "
    "AND powod IN ('zle_haslo', 'proba_hasla')"
)
_WARUNEK_SUKCESU_ADRESU = "wynik = 'sukces' AND etap = 'drugi_skladnik'"
assert f"'{PROBA_HASLA}'" in _WARUNEK_BLEDOW_HASLA

#: Ostatni udany drugi składnik z klucza adresu PO `ts > ?`: sukces
#: starszy niż okno i tak nie przesuwa początku liczenia błędów, więc
#: ograniczenie od dołu nie zmienia wyniku, a pozwala zejść po indeksie.
_SQL_SUKCES_ADRESU = (
    "SELECT max(ts) FROM dziennik_logowan WHERE klucz_adresu = ? "
    f"AND {_WARUNEK_SUKCESU_ADRESU} AND ts > ?"
)
_SQL_BLEDY_HASLA = (
    "SELECT ts FROM dziennik_logowan WHERE klucz_adresu = ? "
    f"AND {_WARUNEK_BLEDOW_HASLA} AND ts > ? ORDER BY ts"
)


def bledne_hasla_adresu(conn: sqlite3.Connection, klucz_adresu: str, od: datetime) -> list[datetime]:
    """Chwile błędnych haseł z tego klucza adresu od `od` i od ostatniego
    udanego logowania z niego (sukces zeruje dławienie), najstarsze
    pierwsze. Liczą się hasła przy logowaniu i przy jednorazowym linku
    rejestracji, także próby w toku (`PROBA_HASLA`, patrz
    `zarezerwuj_probe_hasla`). Wpisy dławienia (`powod = 'dlawienie'`)
    się nie liczą: odmowa bez sprawdzenia hasła nie jest kolejnym błędem
    (to też powód, dla którego zwijanie ich w jeden wpis na minutę nie
    zmienia dławienia)."""
    od_ts = ts(od)
    sukces = conn.execute(_SQL_SUKCES_ADRESU, (klucz_adresu, od_ts)).fetchone()[0]
    if sukces is not None:
        od_ts = sukces
    return [z_ts(wiersz[0]) for wiersz in conn.execute(_SQL_BLEDY_HASLA, (klucz_adresu, od_ts))]


#: Co najwyżej jeden wpis `dlawienie` na klucz adresu w tym oknie; kolejne
#: dławione żądania zwiększają `powtorzen` tego wpisu (dziennik nie rośnie
#: o wiersz na każde żądanie, a liczba prób zostaje w bazie).
OKNO_WPISU_DLAWIENIA = timedelta(minutes=1)


def zarezerwuj_probe_hasla(
    conn: sqlite3.Connection,
    *,
    teraz: datetime,
    okno_od: datetime,
    login: str,
    adres: str,
    klucz_adresu: str,
    etap: EtapLogowania,
    dlawiony_do: Callable[[list[datetime]], datetime | None],
) -> tuple[int, datetime | None]:
    """Próba hasła pobrana PRZED sprawdzeniem hasła, w `BEGIN IMMEDIATE`:
    błędy klucza adresu (`bledne_hasla_adresu` od `okno_od`) idą do
    `dlawiony_do` (reguła dławienia z `web.auth`), a wpis w dzienniku
    powstaje w tej samej transakcji — `dlawienie`, gdy adres czeka, albo
    `PROBA_HASLA`, liczony od razu jak błąd. Równoległa seria z jednego
    adresu nie sprawdzi więc więcej haseł, niż dławienie przepuszcza.

    Dławione żądania (hasła nie sprawdzono) zwijają się: gdy ten klucz
    adresu ma już wpis `dlawienie` z ostatniej minuty, rośnie jego
    `powtorzen`, a nowego wiersza nie ma (inaczej
    dziennik rósł o wiersz na każde żądanie). Decyzji dławienia to nie
    zmienia, bo wpisy `dlawienie` się w niej nie liczą.

    Zwraca (id wpisu, do kiedy adres czeka); `None` w drugim polu:
    wolno sprawdzić hasło, a wynik wpisuje `zakoncz_probe_hasla`."""
    conn.execute("BEGIN IMMEDIATE")
    try:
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
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return wpis, do


#: Ostatni wpis `dlawienie` klucza adresu po `ts > ?`. Literał
#: `'dlawienie'` = warunek indeksu częściowego `dziennik_dlawienie`.
_SQL_DLAWIENIE_WPIS = (
    "SELECT id FROM dziennik_logowan WHERE klucz_adresu = ? AND powod = 'dlawienie' "
    "AND ts > ? ORDER BY ts DESC LIMIT 1"
)


def _zwin_dlawienie(conn: sqlite3.Connection, klucz_adresu: str, teraz: datetime) -> int:
    """Id wpisu `dlawienie` tego klucza adresu z ostatniej minuty po
    zwiększeniu jego `powtorzen`; 0, gdy takiego wpisu nie ma."""
    wiersz = conn.execute(
        _SQL_DLAWIENIE_WPIS, (klucz_adresu, ts(teraz - OKNO_WPISU_DLAWIENIA))
    ).fetchone()
    if wiersz is None:
        return 0
    conn.execute("UPDATE dziennik_logowan SET powtorzen = powtorzen + 1 WHERE id = ?", (wiersz[0],))
    return int(wiersz[0])


def zakoncz_probe_hasla(
    conn: sqlite3.Connection, wpis_id: int, *, wynik: WynikLogowania, powod: str
) -> None:
    """Wynik sprawdzenia hasła w wpisie z `zarezerwuj_probe_hasla`."""
    zmienione = conn.execute(
        "UPDATE dziennik_logowan SET wynik = ?, powod = ? WHERE id = ? AND powod = ?",
        (wynik, powod, wpis_id, PROBA_HASLA),
    ).rowcount
    if zmienione != 1:
        raise KontoError(f"Wpis logowania nr {wpis_id} nie jest próbą hasła w toku.", kod="konto.magazyn")


# --- konto ---------------------------------------------------------------


@dataclass(frozen=True)
class Konto:
    id: int
    login: str
    haslo_hash: str
    zablokowane_do: datetime | None
    bledy_drugiego: int


def _konto(wiersz: tuple[Any, ...] | None) -> Konto | None:
    if wiersz is None:
        return None
    return Konto(
        id=int(wiersz[0]),
        login=str(wiersz[1]),
        haslo_hash=str(wiersz[2]),
        zablokowane_do=None if wiersz[3] is None else z_ts(str(wiersz[3])),
        bledy_drugiego=int(wiersz[4]),
    )


_KOLUMNY_KONTA = "id, login, haslo_hash, zablokowane_do, bledy_drugiego"


def zaloz_konto(conn: sqlite3.Connection, login: str, haslo_hash: str, *, teraz: datetime) -> int:
    if konto_po_loginie(conn, login) is not None:
        raise KontoError(f"Konto {login!r} już istnieje.", kod="konto.magazyn")
    kursor = conn.execute(
        "INSERT INTO konto (login, haslo_hash, utworzono_ts) VALUES (?, ?, ?)",
        (login, haslo_hash, ts(teraz)),
    )
    return int(kursor.lastrowid or 0)


def konto_po_loginie(conn: sqlite3.Connection, login: str) -> Konto | None:
    return _konto(
        conn.execute(f"SELECT {_KOLUMNY_KONTA} FROM konto WHERE login = ?", (login,)).fetchone()
    )


def konto_po_id(conn: sqlite3.Connection, konto_id: int) -> Konto | None:
    return _konto(
        conn.execute(f"SELECT {_KOLUMNY_KONTA} FROM konto WHERE id = ?", (konto_id,)).fetchone()
    )


#: Warunek „konto nie jest zablokowane w chwili `?`” (blokada minęła albo jej nie ma).
_NIEZABLOKOWANE = "(zablokowane_do IS NULL OR zablokowane_do <= ?)"


def pobierz_probe_drugiego(
    conn: sqlite3.Connection,
    konto_id: int,
    *,
    teraz: datetime,
    limit: int,
    czas_blokady: timedelta,
    zawieszona_po: timedelta,
) -> int | None:
    """Pobiera próbę drugiego składnika PRZED weryfikacją: jednym
    `UPDATE … RETURNING` sprawdza blokadę i limit i zwiększa licznik.
    Zwraca numer próby (1…`limit`) albo `None`, gdy konto jest
    zablokowane albo cały limit pobrały próby, które jeszcze trwają.

    Licznik rośnie, zanim cokolwiek zostanie zweryfikowane, więc
    równoległe żądania (pula wątków strony) nie zweryfikują więcej niż
    `limit` składników na okres blokady.
    Sukces zeruje licznik (`potwierdz_drugi_skladnik`), błąd
    przy wyczerpanym limicie blokuje konto (`zablokuj_po_bledach`).

    Próba, po której padł proces (nikt nie wywołał ani sukcesu, ani
    błędu), zostawiłaby licznik na limicie bez blokady na zawsze.
    Dlatego przed pobraniem: licznik na limicie,
    brak blokady i ostatnia próba starsza niż `zawieszona_po` to zwykła
    blokada na `czas_blokady` (przerwane próby liczą się jak błędy), która
    potem wygasa."""
    zablokuj_po_bledach(
        conn,
        konto_id,
        do=teraz + czas_blokady,
        limit=limit,
        ostatnia_proba_przed=teraz - zawieszona_po,
    )
    # `fetchall`, nie `fetchone`: w autocommit zapis zatwierdza się
    # dopiero po dojściu instrukcji do końca.
    wiersze = conn.execute(
        "UPDATE konto SET bledy_drugiego = bledy_drugiego + 1, proba_ts = ? "
        f"WHERE id = ? AND {_NIEZABLOKOWANE} AND bledy_drugiego < ? RETURNING bledy_drugiego",
        (ts(teraz), konto_id, ts(teraz), limit),
    ).fetchall()
    return int(wiersze[0][0]) if wiersze else None


def potwierdz_drugi_skladnik(conn: sqlite3.Connection, konto_id: int, *, teraz: datetime) -> bool:
    """Po poprawnym drugim składniku: licznik od zera, ale tylko gdy konto
    nadal nie jest zablokowane. `False`: blokada zapadła w trakcie
    weryfikacji (równoległa próba wyczerpała limit) — sukcesu nie wolno
    uznać."""
    return (
        conn.execute(
            f"UPDATE konto SET bledy_drugiego = 0 WHERE id = ? AND {_NIEZABLOKOWANE}",
            (konto_id, ts(teraz)),
        ).rowcount
        == 1
    )


def zablokuj_po_bledach(
    conn: sqlite3.Connection,
    konto_id: int,
    *,
    do: datetime,
    limit: int,
    ostatnia_proba_przed: datetime | None = None,
) -> bool:
    """Twarda blokada do chwili `do` (licznik od zera, sesje konta
    usunięte), jeśli licznik doszedł do `limit`. `False`, gdy nie doszedł
    albo zdążył go wyzerować sukces lub inna blokada.

    `ostatnia_proba_przed` (rozliczenie próby zawieszonej, patrz
    `pobierz_probe_drugiego`): blokuje tylko, gdy ostatnia pobrana próba
    jest starsza niż ta chwila (albo nie ma jej śladu w `proba_ts`), więc
    próby trwające teraz nie są przedwcześnie rozliczane."""
    warunek = ""
    parametry: tuple[Any, ...] = (ts(do), konto_id, limit)
    if ostatnia_proba_przed is not None:
        warunek = " AND (proba_ts IS NULL OR proba_ts < ?)"
        parametry = (*parametry, ts(ostatnia_proba_przed))
    conn.execute("BEGIN IMMEDIATE")
    try:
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
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return zablokowano


def zmien_haslo(conn: sqlite3.Connection, konto_id: int, haslo_hash: str) -> int:
    """Nowy skrót hasła; w tej samej transakcji znikają wszystkie sesje
    konta (także zalogowane) i niezużyte linki rejestracji drugiego
    składnika. Zwraca liczbę usuniętych sesji."""
    with transakcja(conn):
        if conn.execute("UPDATE konto SET haslo_hash = ? WHERE id = ?", (haslo_hash, konto_id)).rowcount != 1:
            raise KontoError(f"Nie ma konta nr {konto_id}.", kod="konto.magazyn")
        sesje = conn.execute("DELETE FROM sesja WHERE konto_id = ?", (konto_id,)).rowcount
        conn.execute("DELETE FROM link_rejestracji WHERE konto_id = ? AND uzyto_ts IS NULL", (konto_id,))
    return int(sesje)


def jednostka(conn: sqlite3.Connection) -> AbstractContextManager[sqlite3.Connection]:
    """Jedna transakcja na krok konta. Wołający spoza `konta/` (strona, wiersz poleceń) biorą ją stąd,
    bo `web/` nie otwiera transakcji bezpośrednio. Funkcje tego modułu wewnątrz zagnieżdżają się przez SAVEPOINT."""
    return transakcja(conn)


def odblokuj_konto(conn: sqlite3.Connection, konto_id: int) -> None:
    conn.execute(
        "UPDATE konto SET zablokowane_do = NULL, bledy_drugiego = 0 WHERE id = ?", (konto_id,)
    )


# --- drugie składniki i kody zapasowe -------------------------------------


@dataclass(frozen=True)
class DrugiSkladnik:
    id: int
    konto_id: int
    rodzaj: str
    dane: dict[str, Any]


def dodaj_drugi_skladnik(
    conn: sqlite3.Connection,
    konto_id: int,
    rodzaj: RodzajSkladnika,
    dane: dict[str, Any],
    *,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO drugi_skladnik (konto_id, rodzaj, dane, utworzono_ts) VALUES (?, ?, ?, ?)",
        (konto_id, rodzaj, json.dumps(dane, sort_keys=True), ts(teraz)),
    )
    return int(kursor.lastrowid or 0)


def drugie_skladniki(conn: sqlite3.Connection, konto_id: int) -> list[DrugiSkladnik]:
    return [
        DrugiSkladnik(int(w[0]), int(w[1]), str(w[2]), json.loads(w[3]))
        for w in conn.execute(
            "SELECT id, konto_id, rodzaj, dane FROM drugi_skladnik WHERE konto_id = ? ORDER BY id",
            (konto_id,),
        )
    ]


def zmien_dane_skladnika(
    conn: sqlite3.Connection, skladnik_id: int, dane: dict[str, Any], *, poprzednie: dict[str, Any]
) -> bool:
    """Podmiana danych składnika (licznik passkey, ostatni krok TOTP) pod
    warunkiem, że w bazie wciąż są `poprzednie` — dwa równoległe żądania z
    tym samym kodem TOTP nie przejdą oba. `False`, gdy ktoś był pierwszy."""
    zmienione = conn.execute(
        "UPDATE drugi_skladnik SET dane = ? WHERE id = ? AND dane = ?",
        (json.dumps(dane, sort_keys=True), skladnik_id, json.dumps(poprzednie, sort_keys=True)),
    ).rowcount
    return zmienione == 1


def zapisz_kody_zapasowe(conn: sqlite3.Connection, konto_id: int, skroty: list[str]) -> None:
    """Nowy komplet kodów zapasowych zastępuje poprzedni (stare przestają działać)."""
    with transakcja(conn):
        conn.execute("DELETE FROM kod_zapasowy WHERE konto_id = ?", (konto_id,))
        conn.executemany(
            "INSERT INTO kod_zapasowy (konto_id, skrot) VALUES (?, ?)",
            [(konto_id, skrot) for skrot in skroty],
        )


def niezuzyte_kody_zapasowe(conn: sqlite3.Connection, konto_id: int) -> list[tuple[int, str]]:
    return [
        (int(w[0]), str(w[1]))
        for w in conn.execute(
            "SELECT id, skrot FROM kod_zapasowy WHERE konto_id = ? AND uzyto_ts IS NULL ORDER BY id",
            (konto_id,),
        )
    ]


def zuzyj_kod_zapasowy(conn: sqlite3.Connection, kod_id: int, *, teraz: datetime) -> bool:
    """`False`, gdy kod zużyło już inne żądanie."""
    return (
        conn.execute(
            "UPDATE kod_zapasowy SET uzyto_ts = ? WHERE id = ? AND uzyto_ts IS NULL",
            (ts(teraz), kod_id),
        ).rowcount
        == 1
    )


def usun_drugie_skladniki(conn: sqlite3.Connection, konto_id: int) -> int:
    """Reset 2FA: znikają TOTP, passkeye, kody zapasowe, linki i sesje konta.
    Zwraca liczbę usuniętych składników (bez kodów)."""
    with transakcja(conn):
        usuniete = conn.execute("DELETE FROM drugi_skladnik WHERE konto_id = ?", (konto_id,)).rowcount
        conn.execute("DELETE FROM kod_zapasowy WHERE konto_id = ?", (konto_id,))
        conn.execute("DELETE FROM link_rejestracji WHERE konto_id = ?", (konto_id,))
        conn.execute("DELETE FROM sesja WHERE konto_id = ?", (konto_id,))
    return int(usuniete)


# --- jednorazowe linki rejestracji drugiego składnika ---------------------


def zapisz_link_rejestracji(
    conn: sqlite3.Connection, konto_id: int, skrot: str, *, wygasa: datetime
) -> None:
    conn.execute(
        "INSERT INTO link_rejestracji (skrot, konto_id, wygasa_ts) VALUES (?, ?, ?)",
        (skrot, konto_id, ts(wygasa)),
    )


def zuzyj_link_rejestracji(
    conn: sqlite3.Connection, skrot: str, konto_id: int, *, teraz: datetime
) -> bool:
    """`True`, gdy link tego konta istnieje, nie wygasł i nie był użyty —
    i od tej chwili jest użyty. Link innego konta zostaje nietknięty."""
    return (
        conn.execute(
            "UPDATE link_rejestracji SET uzyto_ts = ? WHERE skrot = ? AND konto_id = ? "
            "AND uzyto_ts IS NULL AND wygasa_ts > ?",
            (ts(teraz), skrot, konto_id, ts(teraz)),
        ).rowcount
        == 1
    )


def link_rejestracji_wazny(conn: sqlite3.Connection, skrot: str, *, teraz: datetime) -> bool:
    """Czy link da się jeszcze użyć (bez zużywania go)."""
    return (
        conn.execute(
            "SELECT 1 FROM link_rejestracji WHERE skrot = ? AND uzyto_ts IS NULL AND wygasa_ts > ?",
            (skrot, ts(teraz)),
        ).fetchone()
        is not None
    )


# --- sesje strony ---------------------------------------------------------


@dataclass(frozen=True)
class Sesja:
    skrot_tokenu: str
    konto_id: int
    stan: str
    entity_id: str
    csrf: str
    dane: dict[str, Any]
    utworzono: datetime
    ostatnia_aktywnosc: datetime
    wygasa: datetime


def zapisz_sesje(
    conn: sqlite3.Connection,
    *,
    skrot_tokenu: str,
    konto_id: int,
    stan: StanSesji,
    entity_id: str,
    csrf: str,
    teraz: datetime,
    wygasa: datetime,
) -> None:
    conn.execute(
        "INSERT INTO sesja (skrot_tokenu, konto_id, stan, entity_id, csrf, utworzono_ts, "
        "ostatnia_aktywnosc_ts, wygasa_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (skrot_tokenu, konto_id, stan, entity_id, csrf, ts(teraz), ts(teraz), ts(wygasa)),
    )


def sesja_po_skrocie(conn: sqlite3.Connection, skrot_tokenu: str) -> Sesja | None:
    w = conn.execute(
        "SELECT skrot_tokenu, konto_id, stan, entity_id, csrf, dane, utworzono_ts, "
        "ostatnia_aktywnosc_ts, wygasa_ts FROM sesja WHERE skrot_tokenu = ?",
        (skrot_tokenu,),
    ).fetchone()
    if w is None:
        return None
    return Sesja(
        skrot_tokenu=str(w[0]),
        konto_id=int(w[1]),
        stan=str(w[2]),
        entity_id=str(w[3]),
        csrf=str(w[4]),
        dane=json.loads(w[5]),
        utworzono=z_ts(str(w[6])),
        ostatnia_aktywnosc=z_ts(str(w[7])),
        wygasa=z_ts(str(w[8])),
    )


def odnotuj_aktywnosc(conn: sqlite3.Connection, skrot_tokenu: str, *, teraz: datetime) -> None:
    conn.execute(
        "UPDATE sesja SET ostatnia_aktywnosc_ts = ? WHERE skrot_tokenu = ?",
        (ts(teraz), skrot_tokenu),
    )


def zmien_dane_sesji(conn: sqlite3.Connection, skrot_tokenu: str, dane: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE sesja SET dane = ? WHERE skrot_tokenu = ?",
        (json.dumps(dane, sort_keys=True), skrot_tokenu),
    )


def usun_sesje(conn: sqlite3.Connection, skrot_tokenu: str) -> bool:
    return conn.execute("DELETE FROM sesja WHERE skrot_tokenu = ?", (skrot_tokenu,)).rowcount == 1


def usun_wygasle_sesje(conn: sqlite3.Connection, *, teraz: datetime) -> int:
    return int(conn.execute("DELETE FROM sesja WHERE wygasa_ts <= ?", (ts(teraz),)).rowcount)


def zmien_podmiot_sesji(conn: sqlite3.Connection, skrot_tokenu: str, entity_id: str, csrf: str) -> bool:
    """Podmiot (`entity_id`) zalogowanej sesji i jej nowy token CSRF. Zmienia wyłącznie sesję o
    tym skrócie; `False`, gdy sesji nie ma albo nie jest zalogowana. Nowy CSRF unieważnia formularze
    otwarte przed przełączeniem, bo ich pola są związane z poprzednim podmiotem. Czy podmiot wolno
    wybrać, rozstrzyga wołający (rejestr podmiotów)."""
    return (
        conn.execute(
            "UPDATE sesja SET entity_id = ?, csrf = ? WHERE skrot_tokenu = ? AND stan = 'zalogowana'",
            (entity_id, csrf, skrot_tokenu),
        ).rowcount
        == 1
    )


def ustaw_dana_sesji(conn: sqlite3.Connection, skrot_tokenu: str, klucz: str, wartosc: str) -> bool:
    """Jeden płaski klucz w `sesja.dane` (`json_set`), bez nadpisywania
    pozostałych kluczy — w odróżnieniu od `zmien_dane_sesji`, które
    zastępuje całość i przy współbieżnych żądaniach zgubiłoby cudze
    wpisy. `False`, gdy sesji nie ma."""
    if not (0 < len(klucz) <= 80 and klucz.isascii() and klucz.replace("_", "").isalnum()):
        raise ValueError(f"Zły klucz danych sesji: {klucz!r}.")
    return (
        conn.execute(
            "UPDATE sesja SET dane = json_set(dane, ?, ?) WHERE skrot_tokenu = ?",
            (f"$.{klucz}", wartosc, skrot_tokenu),
        ).rowcount
        == 1
    )

"""Jednostka pracy: jedna transakcja na jedną operację biznesową.

Blok zewnętrzny otwiera `BEGIN IMMEDIATE`, więc blokada pisarza jest od razu, a nie
przy pierwszym zapisie. Bloki zagnieżdżone idą przez `SAVEPOINT`, bo SQLite nie
zagnieżdża `BEGIN`. Commit następuje tylko na wyjściu z bloku zewnętrznego.

`conn.commit()` w środku bloku kasuje savepointy SQLite, więc wycofanie nie ma dokąd
wrócić. Taki stan zgłasza `BladTransakcji` zamiast po cichu zostawiać część zapisów.

Przy pełnym dysku, błędzie IO, braku pamięci i przerwaniu SQLite sam wycofuje transakcję.
Wtedy pierwotny błąd idzie dalej bez zmiany, a `BladTransakcji` zostaje dla bloku zakończonego
w środku przez kod programu.

Operacje nieodwracalne poza bazą (plik na dysku) rejestruje się przez
`po_zatwierdzeniu`. Wykonują się dopiero po udanym commicie.

Zapis, który potrzebuje wpisu powstałego dopiero w tym bloku, rejestruje się przez `przed_zatwierdzeniem`.
Akcja wykonuje się tuż przed commitem, w tej samej transakcji, a jej błąd wycofuje cały blok.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass


class BladTransakcji(ValueError):
    """Błąd programu: blok transakcji jest zepsuty albo brakuje bloku. Użytkownik go nie naprawi."""


_KOMUNIKAT_ZAKONCZONEGO_BLOKU = (
    "Blok transakcji został zakończony w środku przez commit albo rollback. "
    "Zapisy zrobione wcześniej mogą już być w bazie, a akcje po zatwierdzeniu nie zostały wykonane."
)


# Zajętość (BUSY, LOCKED) oznacza, że inny proces trzyma bazę. FULL, IOERR, INTERRUPT i NOMEM SQLite
# wycofuje sam (dokumentacja SQLite, "Response To Errors Within A Transaction"). Ta jedna lista decyduje,
# które błędy idą do wołającego bez zmiany.
_KODY_ZAJETOSCI = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
_KODY_PRZEPUSZCZANE = (
    *_KODY_ZAJETOSCI,
    sqlite3.SQLITE_FULL,
    sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_INTERRUPT,
    sqlite3.SQLITE_NOMEM,
)


@dataclass(frozen=True, slots=True)
class _Poziom:
    # Akcje przed zatwierdzeniem idą w transakcji, więc ich błąd cofa zapisy całego bloku.
    przed: list[Callable[[], None]]
    # Akcje po zatwierdzeniu idą dopiero po udanym commicie, więc ich błąd nie cofa zapisów.
    po: list[Callable[[], None]]
    # Najwyższy numer wpisu dziennika w chwili startu bloku zewnętrznego. Zagnieżdżony blok ma tę samą wartość.
    granica: int


# Każde połączenie ma stos poziomów. Wpis znika razem z blokiem zewnętrznym, więc słownik nie rośnie.
_STOS: dict[sqlite3.Connection, list[_Poziom]] = {}


def wymagaj_aktywnej(conn: sqlite3.Connection, operacja: str) -> None:
    """Straż dla operacji, które wolno wykonać tylko wewnątrz `transakcja(conn)`."""
    if conn not in _STOS:
        raise BladTransakcji(f"{operacja} wymaga bloku `transakcja(conn)`, bez niego zapis nie jest atomowy")


def granica_wpisow(conn: sqlite3.Connection) -> int:
    """Najwyższy numer wpisu dziennika sprzed bloku. Wpis o większym numerze powstał w tym bloku."""
    wymagaj_aktywnej(conn, "granica_wpisow")
    return _STOS[conn][0].granica


def po_zatwierdzeniu(conn: sqlite3.Connection, akcja: Callable[[], None]) -> None:
    """Rejestruje akcję na po udanym commicie bloku zewnętrznego."""
    wymagaj_aktywnej(conn, "po_zatwierdzeniu")
    _STOS[conn][-1].po.append(akcja)


def przed_zatwierdzeniem(conn: sqlite3.Connection, akcja: Callable[[], None]) -> None:
    """Rejestruje akcję wykonywaną w transakcji tuż przed commitem bloku zewnętrznego.

    Błąd akcji wycofuje cały blok, więc akcja nie zapisuje nic poza tym, co ma wejść razem z resztą bloku.
    """
    wymagaj_aktywnej(conn, "przed_zatwierdzeniem")
    _STOS[conn][-1].przed.append(akcja)


@contextmanager
def transakcja(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    zewnetrzny = conn not in _STOS
    if zewnetrzny:
        _STOS[conn] = []
    stos = _STOS[conn]
    nazwa = f"silnik_sp_{len(stos)}"
    try:
        conn.execute("BEGIN IMMEDIATE" if zewnetrzny else f"SAVEPOINT {nazwa}")
        # Granicę czyta się po BEGIN, żeby leżała w tej samej blokadzie pisarza co reszta bloku.
        granica = _granica_dziennika(conn) if zewnetrzny else stos[0].granica
    except BaseException:
        if zewnetrzny:
            if conn.in_transaction:
                conn.rollback()
            del _STOS[conn]
        raise
    stos.append(_Poziom([], [], granica))
    try:
        yield conn
    except BaseException as wyjatek:
        # Stan sprawdza się przed wycofaniem, bo rollback bez transakcji nie zgłasza błędu.
        zakonczony = zewnetrzny and not conn.in_transaction
        _wycofaj(conn, stos, nazwa, zewnetrzny, wyjatek)
        if zakonczony and not _przepuszczany(wyjatek):
            raise BladTransakcji(_KOMUNIKAT_ZAKONCZONEGO_BLOKU) from wyjatek
        raise
    _zatwierdz(conn, stos, nazwa, zewnetrzny)


def _wycofaj(
    conn: sqlite3.Connection,
    stos: list[_Poziom],
    nazwa: str,
    zewnetrzny: bool,
    przyczyna: BaseException,
) -> None:
    try:
        if zewnetrzny:
            conn.rollback()
        # Gdy SQLite wycofał cały blok przy przepuszczanym błędzie, savepointu już nie ma i nie ma czego cofać.
        elif conn.in_transaction or not _przepuszczany(przyczyna):
            conn.execute(f"ROLLBACK TO {nazwa}")
            conn.execute(f"RELEASE {nazwa}")
    except sqlite3.Error as blad:
        if _przepuszczany(blad):
            raise
        raise BladTransakcji(
            f"Nie da się wycofać bloku transakcji ({nazwa}): {blad}. "
            "Prawdopodobnie wywołano `commit` w środku bloku, kasując savepointy."
        ) from blad
    finally:
        _zdejmij(conn, stos, zewnetrzny)


def _granica_dziennika(conn: sqlite3.Connection) -> int:
    # Baza bez tabeli dziennika (świeże połączenie przed migracjami) nie ma wpisów, więc granica to zero.
    tabela: tuple[int] | None = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'dziennik_zdarzen'"
    ).fetchone()
    if tabela is None:
        return 0
    wiersz: tuple[int] = conn.execute("SELECT COALESCE(MAX(id), 0) FROM dziennik_zdarzen").fetchone()
    return wiersz[0]


def _kod(blad: sqlite3.Error) -> int:
    # Kod rozszerzony, np. SQLITE_IOERR_WRITE, ma w dolnych ośmiu bitach kod podstawowy.
    return blad.sqlite_errorcode & 0xFF


def zajeta(blad: sqlite3.Error) -> bool:
    """Czy błąd oznacza, że inny proces trzyma bazę. To nie jest błąd programu, więc wołający może go pokazać i ponowić."""
    return isinstance(blad, sqlite3.OperationalError) and _kod(blad) in _KODY_ZAJETOSCI


def _przepuszczany(blad: BaseException) -> bool:
    # SQLite zgłasza SQLITE_NOMEM jako MemoryError, nie jako sqlite3.Error.
    if isinstance(blad, MemoryError):
        return True
    return isinstance(blad, sqlite3.Error) and _kod(blad) in _KODY_PRZEPUSZCZANE


def _zatwierdz(conn: sqlite3.Connection, stos: list[_Poziom], nazwa: str, zewnetrzny: bool) -> None:
    if zewnetrzny and not conn.in_transaction:
        # Commit albo rollback w środku bloku zabrał transakcję, więc akcje po zatwierdzeniu nie mogą się wykonać.
        _zdejmij(conn, stos, zewnetrzny)
        raise BladTransakcji(_KOMUNIKAT_ZAKONCZONEGO_BLOKU)
    try:
        if zewnetrzny:
            # Akcje przed zatwierdzeniem idą przed commitem, więc ich zapisy wchodzą do tej samej transakcji.
            for akcja in stos[-1].przed:
                akcja()
            conn.commit()
        else:
            conn.execute(f"RELEASE {nazwa}")
    except (sqlite3.Error, MemoryError) as blad:
        _wycofaj(conn, stos, nazwa, zewnetrzny, blad)
        # Zajetość i błędy, które SQLite wycofał sam, idą dalej bez zmiany.
        if _przepuszczany(blad):
            raise
        raise BladTransakcji(f"Nie udało się zatwierdzić bloku transakcji: {blad}") from blad
    except BaseException as blad:
        # Błąd akcji przed zatwierdzeniem cofa cały blok i idzie do wołającego bez zmiany.
        _wycofaj(conn, stos, nazwa, zewnetrzny, blad)
        raise
    poziom = _zdejmij(conn, stos, zewnetrzny)
    if zewnetrzny:
        for akcja in poziom.po:
            akcja()
    else:
        # Akcje wewnętrznego bloku czekają na zatwierdzenie bloku zewnętrznego.
        stos[-1].przed.extend(poziom.przed)
        stos[-1].po.extend(poziom.po)


def _zdejmij(conn: sqlite3.Connection, stos: list[_Poziom], zewnetrzny: bool) -> _Poziom:
    poziom = stos.pop()
    if zewnetrzny:
        del _STOS[conn]
    return poziom

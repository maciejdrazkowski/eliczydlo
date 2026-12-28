
"""Jednostka pracy: jedna transakcja na jedną operację biznesową.

Do każdy moduł domenowy commitował sam — 31 wywołań
`conn.commit` w 18 plikach, przy dwóch `rollback` w całym pakiecie.
Skutek był taki, że najdłuższa ścieżka (`uslugi.faktury.wystaw_i_zaksieguj`)
składała się z sześciu niezależnych commitów i awaria w środku zostawiała
fakturę wysłaną do KSeF, ale nieujętą w księdze.

Ten moduł daje jedną bramę: `transakcja`. Wewnątrz bloku nikt nie
commituje — commit następuje raz, na wyjściu z NAJBARDZIEJ ZEWNĘTRZNEGO
bloku, a wyjątek wycofuje całość.

## Dlaczego `SAVEPOINT`, a nie zagnieżdżony `BEGIN`

Zmierzone na tym stosie (Python 3.14.6, SQLite 3.50.4):

    >>> conn.execute("INSERT ...")      # niejawna transakcja wystartowała
    >>> conn.execute("BEGIN IMMEDIATE")
    sqlite3.OperationalError: cannot start a transaction within a transaction

Zagnieżdżenie przez `BEGIN` jest więc niemożliwe. `SAVEPOINT` zagnieżdża
się poprawnie i o niego oparte jest wnętrze tego modułu.

## Pułapka, przez którą ten moduł MUSI iść w parze z usunięciem commitów

Też zmierzone:

    >>> conn.execute("SAVEPOINT sp1")
    >>> conn.execute("INSERT ...")
    >>> conn.commit                    # <- to robił dawniej dziennik.zapisz
    >>> conn.execute("ROLLBACK TO sp1")
    sqlite3.OperationalError: no such savepoint: sp1

`commit` w środku bloku **kasuje savepoint**, a wycofanie przestaje mieć
do czego wrócić. Dlatego `conn.commit` w warstwie domenowej jest
zakazany, a nie tylko niezalecany — i dlatego moduł zamienia tę sytuację w
głośny `BazaError` z kodem `baza.savepoint_zniszczony` zamiast pozwolić, żeby część zapisów po
cichu przetrwała wyjątek.

## Zapisy na dysk

PDF, XML i eksporty CSV/JSONL nie podlegają wycofaniu — rollback bazy
zostawiłby na dysku pliki z danymi, których w bazie już nie ma. Dlatego
rejestruje się je przez `po_zatwierdzeniu` i wykonują się dopiero po
udanym commicie.

Kopia pliku zapisana w bloku, który się wycofa, ma zniknąć z dysku. Robi to
`sprzataj_po_wycofaniu`, osobna kolejka: `bez_sladow` ucina ślady, ale nie
sprzątanie.

## Czego ten moduł NIE robi

Nie obejmuje operacji nieodwracalnych po stronie świata zewnętrznego —
wysyłki do KSeF ani do bramki JPK. Tych nie da się wycofać, więc nie wolno
ich wołać wewnątrz bloku: krótka transakcja zapisuje zamiar, wysyłka idzie
poza blokiem, druga transakcja zapisuje wynik.
"""

from __future__ import annotations

from eliczydlo.bledy import BazaError

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class _StanPolaczenia:
    glebokosc: int = 0
    po_zatwierdzeniu: list[Callable[[], Any]] = field(default_factory=list)
    po_wycofaniu: list[Callable[[BaseException], Any]] = field(default_factory=list)
    # Sprzątanie plików zapisanych w bloku. Nie jest śladem, więc `bez_sladow` go nie rusza.
    sprzatanie: list[Callable[[], Any]] = field(default_factory=list)


#: Stan bloków transakcyjnych, per połączenie.
#:
#: `sqlite3.Connection` nie ma `__dict__` (nie da się doklejać atrybutów)
#: ani nie daje się objąć `weakref` — oba sprawdzone na tym stosie. Zostaje
#: zwykły słownik po obiekcie połączenia, które jest hashowalne. Klucz per
#: POŁĄCZENIE, a nie globalny licznik, bo GUI pracuje na własnym połączeniu
#: w osobnym wątku (`gui/watek_bazy.py`) i dwa połączenia nie mogą sobie
#: mieszać w liczniku.
#:
#: Wpis powstaje przy wejściu w blok zewnętrzny i jest USUWANY przy wyjściu
#: z niego — słownik trzyma więc wyłącznie połączenia z otwartą transakcją
#: i nie rośnie w nieskończoność.
_STAN: dict[sqlite3.Connection, _StanPolaczenia] = {}


def _uruchom_sprzatanie(zadania: list[Callable[[], Any]]) -> None:
    for zadanie in zadania:
        try:
            zadanie()
        except Exception:  # noqa: BLE001 — sprzątanie nie przesłania awarii, która je wywołała
            pass


def glebokosc(conn: sqlite3.Connection) -> int:
    """Ile bloków `transakcja` jest aktualnie otwartych na tym połączeniu."""
    stan = _STAN.get(conn)
    return stan.glebokosc if stan is not None else 0


def aktywna(conn: sqlite3.Connection) -> bool:
    return glebokosc(conn) > 0


def wymagaj_aktywnej(conn: sqlite3.Connection, operacja: str) -> None:
    """Straż dla operacji, które wolno wykonywać wyłącznie w transakcji."""
    if not aktywna(conn):
        raise BazaError(
            f"{operacja} wymaga otwartego bloku `core.transakcja.transakcja(conn)`.\n"
            "Bez niego zapis nie jest atomowy wobec równoległego pisarza, a "
            "przerwanie w połowie zostawia bazę w stanie pośrednim.\n"
            "CO ZROBIĆ: owiń wywołanie w `with transakcja(conn):` — albo w "
            "warstwie `uslugi/`, jeśli operacja jest częścią większej kompozycji.", kod="baza.brak_aktywnej_transakcji"
        )


def po_zatwierdzeniu(conn: sqlite3.Connection, akcja: Callable[[], Any]) -> None:
    """Rejestruje akcję do wykonania PO udanym commicie najbardziej
    zewnętrznego bloku.

    Dla skutków, których nie da się wycofać razem z bazą: zapis PDF,
    nadpisanie eksportu CSV/JSONL, usunięcie pliku. Wywołanie poza blokiem
    transakcji wykonuje akcję natychmiast — dzięki temu wołający nie musi
    wiedzieć, czy akurat jest w transakcji.
    """
    if not aktywna(conn):
        akcja()
        return
    _STAN[conn].po_zatwierdzeniu.append(akcja)


def po_wycofaniu(
    conn: sqlite3.Connection, akcja: Callable[[BaseException], Any]
) -> None:
    """Rejestruje akcję do wykonania PO wycofaniu bloku zewnętrznego —
    czyli wtedy, gdy operacja się NIE powiodła.

    Służy do zostawienia śladu po nieudanej próbie. Zwykły wpis w dzienniku
    zdarzeń takiego śladu nie utrzyma: jest częścią tej samej transakcji,
    więc znika razem z nią.

    Dlaczego nie drugie połączenie (rozważona i odrzucona alternatywa):
    zapis z innego połączenia w trakcie `BEGIN IMMEDIATE` jest niemożliwy —
    zmierzone na tym stosie, `sqlite3.OperationalError: database is locked`
    po upływie `busy_timeout`. Blokada pisarza trwa całą transakcję. Dopiero
    po wycofaniu jest zwolniona i wtedy taki zapis przechodzi.

    Akcja dostaje bazę w stanie SPRZED operacji i musi to uwzględniać:
    zapisuje fakt próby i powód niepowodzenia, nie skutki, których nie ma.

    Wywołanie poza blokiem transakcji nie robi nic — nie ma czego wycofywać.
    """
    if not aktywna(conn):
        return
    _STAN[conn].po_wycofaniu.append(akcja)


def sprzataj_po_wycofaniu(conn: sqlite3.Connection, akcja: Callable[[], Any]) -> None:
    """Rejestruje sprzątanie pliku zapisanego poza bazą w tym bloku.

    Akcja wykonuje się, gdy wycofa się blok, w którym ją zarejestrowano: także blok wewnętrzny (savepoint), nie tylko
    zewnętrzny. Po udanym bloku wewnętrznym zostaje dla zewnętrznego i przepada razem z jego zatwierdzeniem, bo wtedy
    wiersz wskazujący plik zostaje w bazie. Wyjątek z akcji nie przesłania awarii, która ją wywołała.

    Różnica od `po_wycofaniu`: to nie jest ślad o próbie. `bez_sladow` ucina ślady, a sprzątania nie: plik zapisany w
    podglądzie też musi zniknąć. Wywołanie poza blokiem nie robi nic.
    """
    if not aktywna(conn):
        return
    _STAN[conn].sprzatanie.append(akcja)


@contextmanager
def bez_sladow(conn: sqlite3.Connection) -> Generator[None]:
    """Wyciszenie śladów po wycofaniu na czas bloku.

    Akcje `po_wycofaniu` zarejestrowane wewnątrz tego bloku nie wykonają się, gdy zewnętrzny blok pójdzie
    w wycofanie. Przeznaczenie: podgląd, który ma policzyć wynik bez zostawiania śladu po swojej próbie.
    Sprzątanie plików (`sprzataj_po_wycofaniu`) zostaje nietknięte: plik zapisany w podglądzie też znika.
    Wymaga otwartego bloku `transakcja`, bo bez niego nie ma czego wycofywać.
    """
    wymagaj_aktywnej(conn, "bez_sladow")
    stan = _STAN[conn]
    ile_sladow = len(stan.po_wycofaniu)
    try:
        yield
    finally:
        del stan.po_wycofaniu[ile_sladow:]


def _zalegly_zapis(blad: BaseException) -> bool:
    """Czy to zaległy zapis pliku z `plik_wyniku`. Sprawdzane po nazwie klasy w łańcuchu dziedziczenia:
    `plik_wyniku` importuje ten moduł, więc import tej klasy wprost dałby cykl."""
    return any(klasa.__name__ == "PlikWynikuError" for klasa in type(blad).__mro__)


def _wykonaj_po_commicie(akcje: list[Callable[[], Any]]) -> None:
    """Wykonuje akcje po commicie. Awaria jednej nie zabiera pozostałych: błędy zbiera, a po ostatniej akcji
    podnosi jeden. Pierwszeństwo ma błąd, który nie jest zaległym zapisem pliku, bo ten ma własną drogę naprawy
    (`plik ponow`). Pozostałe błędy trafiają do notatek podniesionego wyjątku."""
    bledy: list[Exception] = []
    for akcja in akcje:
        try:
            akcja()
        except Exception as blad:  # noqa: BLE001 — każda akcja dostaje swoją szansę, błąd wraca niżej
            bledy.append(blad)
    if not bledy:
        return
    glowny = next((b for b in bledy if not _zalegly_zapis(b)), bledy[0])
    for pozostaly in bledy:
        if pozostaly is not glowny:
            glowny.add_note(f"Kolejny błąd po zatwierdzeniu: {type(pozostaly).__name__}: {pozostaly}")
    raise glowny


@contextmanager
def transakcja(conn: sqlite3.Connection) -> Generator[sqlite3.Connection]:
    """Jedna transakcja na jedną operację biznesową.

    Blok zewnętrzny otwiera `BEGIN IMMEDIATE` (blokada pisarza od razu, a
    nie dopiero przy pierwszym zapisie — inaczej dwa równoległe procesy
    mogłyby policzyć ten sam „następny" numer faktury i dopiero jeden z
    nich dostałby `database is locked`). Bloki zagnieżdżone używają
    `SAVEPOINT`, więc kompozycja w `uslugi/` może wołać funkcje domenowe,
    które same też otwierają transakcję.

    Commit następuje wyłącznie na wyjściu z bloku zewnętrznego. Wyjątek na
    dowolnej głębokości wycofuje do początku odpowiedniego poziomu i leci
    dalej bez zmiany typu.
    """
    stan = _STAN.get(conn)
    if stan is None:
        stan = _StanPolaczenia()
        _STAN[conn] = stan

    poziom = stan.glebokosc
    zewnetrzny = poziom == 0
    nazwa_savepointu = None if zewnetrzny else f"eliczydlo_sp_{poziom}"
    # Akcje zarejestrowane przed tym blokiem zostają; wszystko dopisane od tego miejsca należy do bloku.
    ile_plikow = len(stan.po_zatwierdzeniu)
    ile_sprzatan = len(stan.sprzatanie)

    if zewnetrzny:
        conn.execute("BEGIN IMMEDIATE")
    else:
        conn.execute(f"SAVEPOINT {nazwa_savepointu}")

    stan.glebokosc = poziom + 1

    def _zdejmij_kolejki() -> tuple[
        list[Callable[[], Any]],
        list[Callable[[BaseException], Any]],
        list[Callable[[], Any]],
    ]:
        """Zabiera wszystkie kolejki i kasuje wpis połączenia ze stanu.

        Wołane raz, przy wyjściu z bloku ZEWNĘTRZNEGO, niezależnie od tego
        czy skończył się commitem czy wycofaniem."""
        zatwierdzenia = stan.po_zatwierdzeniu
        wycofania = stan.po_wycofaniu
        sprzatania = stan.sprzatanie
        del _STAN[conn]
        return zatwierdzenia, wycofania, sprzatania

    def _wycofaj(awaria: BaseException) -> None:
        """Wycofuje ten poziom i — jeśli to poziom zewnętrzny — odpala
        kolejkę śladów po nieudanej próbie."""
        stan.glebokosc = poziom
        if zewnetrzny:
            conn.rollback()
            _, wycofania, sprzatania = _zdejmij_kolejki()
            _uruchom_sprzatanie(sprzatania)
            # Blokada pisarza jest już zwolniona przez `rollback` wyżej,
            # więc te zapisy przechodzą. Wyjątek w śladzie nie może
            # przesłonić pierwotnej przyczyny awarii, która leci wyżej.
            for akcja in wycofania:
                try:
                    akcja(awaria)
                except Exception:  # noqa: BLE001 — ślad nie przesłania awarii
                    pass
            return

        try:
            conn.execute(f"ROLLBACK TO {nazwa_savepointu}")
            conn.execute(f"RELEASE {nazwa_savepointu}")
        except sqlite3.OperationalError as blad_wycofania:
            raise BazaError(
                f"Nie da się wycofać bloku transakcji ({nazwa_savepointu}) — "
                "savepoint zniknął. Prawie na pewno oznacza to, że kod "
                "wewnątrz bloku wywołał `conn.commit()`, który kasuje "
                "savepointy SQLite.\n"
                "SKUTEK: część zapisów z tego bloku została już trwale "
                "zatwierdzona i NIE zostanie cofnięta.\n"
                "CO ZROBIĆ: usuń `conn.commit()` z warstwy domenowej — "
                "commituje wyłącznie `core.transakcja`.", kod="baza.savepoint_zniszczony"
            ) from blad_wycofania
        # Zapis z wycofanego bloku nie powstał, więc jego plik nie może powstać po commicie zewnętrznym.
        del stan.po_zatwierdzeniu[ile_plikow:]
        # Sprzątanie tego bloku wykonuje się teraz, bo jego zapis właśnie wycofano. Reszta zostaje dla zewnętrznego.
        zadania = stan.sprzatanie[ile_sprzatan:]
        del stan.sprzatanie[ile_sprzatan:]
        _uruchom_sprzatanie(zadania)

    try:
        yield conn
    except BaseException as awaria:
        _wycofaj(awaria)
        raise

    # Zamknięcie bloku też może paść — `commit` na pełnym dysku, `RELEASE`
    # po cudzym commicie. Gdyby leciało poza `try`, transakcja zostałaby
    # otwarta, a kolejka śladów nigdy by się nie odpaliła.
    try:
        if zewnetrzny:
            conn.commit()
        else:
            stan.glebokosc = poziom
            conn.execute(f"RELEASE {nazwa_savepointu}")
    except BaseException as awaria:
        _wycofaj(awaria)
        raise

    if not zewnetrzny:
        return

    stan.glebokosc = poziom
    # Sprzątanie zatwierdzonego bloku nie idzie: jego pliki mają zostać, bo ich wiersze są w bazie.
    zatwierdzenia, _, _ = _zdejmij_kolejki()
    _wykonaj_po_commicie(zatwierdzenia)

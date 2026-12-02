"""SQLite + migracje jako zwykłe, numerowane pliki SQL.

Żadnego ORM-a: `core/migrations/NNNN_opis.sql` stosowane po kolei,
zastosowane numery trzymane w `schema_migrations`. Baza jest źródłem
prawdy operacyjnej — poza gitem, odtwarzalna z
eksportów.
"""

from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eliczydlo.core.config import Konfiguracja

MIGRACJE_DIR = Path(__file__).parent / "migrations"

#: Bezpiecznik na czas testów (patrz `polacz`):
#: ustawienie tej zmiennej na "1" jest jedynym sposobem, żeby kod
#: uruchomiony pod pytest mógł otworzyć bazę SQLite POZA katalogiem
#: tymczasowym systemu. Domyślnie brak = bezpiecznik aktywny.
ZMIENNA_DOPUSC_PRODUKCJE_W_TESTACH = "ELICZYDLO_DOPUSC_PRODUKCJE_W_TESTACH"


class ZapisDoProdukcjiWTestachError(RuntimeError):
    """`db.polacz` wywołane pod pytest ze ścieżką POZA katalogiem
    tymczasowym systemu, bez jawnego opt-in.

    Powód istnienia : CLI smoke-test przygotował
    izolowany katalog w `tmp`/scratch, ale `core.config.wczytaj` bez
    jawnie wskazanej konfiguracji i tak znalazła prawdziwe repo (szukanie
    w górę od lokalizacji zainstalowanego pakietu) i realny wpis poszedł
    do prawdziwej `dane/eliczydlo.db`. Skończyło się dobrze tylko dlatego,
    że wpisem był potrzebny i tak remanent. Ten wyjątek zamienia
    "zależy, czy ktoś pamiętał, gdzie stoi" w twardy błąd."""


def _czy_bezpiecznie_pod_pytest(sciezka_bazy: Path) -> bool:
    if "PYTEST_CURRENT_TEST" not in os.environ:
        return True  # nie jesteśmy pod pytest — bezpiecznik nieaktywny
    if os.environ.get(ZMIENNA_DOPUSC_PRODUKCJE_W_TESTACH) == "1":
        return True  # świadomy, jawny opt-in

    katalog_tmp = Path(tempfile.gettempdir()).resolve()
    try:
        sciezka_abs = sciezka_bazy.resolve()
    except OSError:
        return False
    return sciezka_abs == katalog_tmp or katalog_tmp in sciezka_abs.parents


#: Domyślny `PRAGMA busy_timeout` (ms) — patrz `README.md` tego modułu,
#: sekcja "Model połączeń z bazą": bez tego
#: drugie połączenie (np. zadanie Harmonogramu Windows `ksef pull` w
#: trakcie otwartego okna GUI) dostaje natychmiastowy `database is
#: locked` zamiast poczekać na zwolnienie blokady.
DOMYSLNY_BUSY_TIMEOUT_MS = 5000


def _utworz_plik_wedlug_umaski(sciezka_bazy: Path) -> None:
    """Zakłada brakujący plik bazy z trybem 0666 minus umaska procesu.

    SQLite tworzy nowy plik z trybem 0644, a umaska bitu zapisu dla grupy
    nie doda: na serwerze (`UMask=0007` w unitach) baza wychodziła 0640 i
    proces strony, który pisze do niej przez grupę `eliczydlo`, nie mógł
    zapisać. Plik `-wal` i `-shm` SQLite
    zakłada z trybem bazy, więc wystarczy pilnować samej bazy. Laptop
    (umaska 022, Windows) dostaje 0644 jak dotąd. Istniejącego pliku nie
    rusza (`O_EXCL`)."""
    try:
        deskryptor = os.open(sciezka_bazy, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except FileExistsError:
        return
    os.close(deskryptor)


def polacz(
    sciezka_bazy: Path,
    *,
    check_same_thread: bool = True,
    busy_timeout_ms: int = DOMYSLNY_BUSY_TIMEOUT_MS,
) -> sqlite3.Connection:
    """Otwiera połączenie SQLite.

    `check_same_thread=False` jest jawnym parametrem — GUI (+)
    otwiera JEDNO połączenie na wątku roboczym, który jest jego
    wyłącznym właścicielem (interfejs nigdy nie
    dotyka bazy bezpośrednio, wątek roboczy owszem). Domyślnie
    `True`, zgodnie z domyślnym zachowaniem `sqlite3` — CLI, gdzie
    jedno połączenie żyje na jednym wątku, nie musi nic zmieniać.

    `busy_timeout_ms`: patrz `DOMYSLNY_BUSY_TIMEOUT_MS` i README modułu:
    bez tego równoległy zapis (np. `ksef
    pull` z Harmonogramu Windows w trakcie otwartego GUI) kończy się
    natychmiastowym `database is locked` zamiast odczekania."""
    if not _czy_bezpiecznie_pod_pytest(sciezka_bazy):
        raise ZapisDoProdukcjiWTestachError(
            "Test próbuje otworzyć bazę SQLite POZA katalogiem "
            f"tymczasowym systemu: {sciezka_bazy.resolve()}\n"
            "Pod pytest baza MUSI leżeć pod katalogiem tymczasowym "
            "(np. fixture `tmp_path`) — inaczej test może dopisać do "
            "prawdziwej księgi podatkowej.\n"
            "CO ZROBIĆ: użyj `tmp_path` (albo innej ścieżki pod "
            f"{tempfile.gettempdir()}) zamiast tej ścieżki. Jeśli to "
            "naprawdę zamierzone (świadomy test na realnej bazie), "
            "ustaw jawnie zmienną środowiskową "
            f"{ZMIENNA_DOPUSC_PRODUKCJE_W_TESTACH}=1 dla tego uruchomienia."
        )
    sciezka_bazy.parent.mkdir(parents=True, exist_ok=True)
    _utworz_plik_wedlug_umaski(sciezka_bazy)
    # `isolation_level=None` wyłącza niejawne transakcje modułu `sqlite3`.
    # Bez tego pierwszy zapis otwiera transakcję, która — po usunięciu
    # `conn.commit` z warstwy domenowej — nie zostałaby nigdy
    # zamknięta, a `BEGIN IMMEDIATE` w `core.transakcja.transakcja`
    # kończyłby się `cannot start a transaction within a transaction`.
    # Odtąd transakcje otwiera wyłącznie `core.transakcja`; zapis poza
    # blokiem zatwierdza się sam, natychmiast.
    conn = sqlite3.connect(
        sciezka_bazy, check_same_thread=check_same_thread, isolation_level=None
    )
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _zapewnij_tabele_migracji(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            wersja TEXT PRIMARY KEY,
            zastosowano TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        )
        """
    )
    conn.commit()


def zastosowane_migracje(conn: sqlite3.Connection) -> set[str]:
    _zapewnij_tabele_migracji(conn)
    rows = conn.execute("SELECT wersja FROM schema_migrations").fetchall()
    return {r[0] for r in rows}


def dostepne_migracje(katalog: Path = MIGRACJE_DIR) -> list[Path]:
    return sorted(katalog.glob("*.sql"))


def oczekujace_migracje(
    conn: sqlite3.Connection, katalog: Path = MIGRACJE_DIR
) -> list[str]:
    """Migracje z `katalog`, których baza jeszcze nie ma (nazwy plików bez
    rozszerzenia, w kolejności stosowania). Tylko ODCZYT.

    W odróżnieniu od `zastosowane_migracje` nie zakłada tabeli
    `schema_migrations`: pytają o to klienci, którym migrować NIE WOLNO
    (`[baza] migracja_przy_starcie = false`, `klienci.sesja.otworz_baze`),
    więc samo pytanie nie może zmieniać bazy. Baza bez tej tabeli ma
    oczekujące wszystkie migracje."""
    tabela = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    zastosowane: set[str] = set()
    if tabela is not None:
        zastosowane = {
            r[0] for r in conn.execute("SELECT wersja FROM schema_migrations").fetchall()
        }
    return [p.stem for p in dostepne_migracje(katalog) if p.stem not in zastosowane]


_COMMIT_SKRYPTU = re.compile(r"^[ \t]*COMMIT;[ \t]*$", re.MULTILINE)
#: Prawdziwe przełączenie `PRAGMA foreign_keys` (początek linii), nie wzmianka
#: o nim w komentarzu migracji.
_PRAGMA_KLUCZE_OBCE = re.compile(
    r"^[ \t]*PRAGMA foreign_keys\s*=", re.MULTILINE | re.IGNORECASE
)
#: Wersja migracji = nazwa pliku bez rozszerzenia; trafia do literału SQL.
_WERSJA_MIGRACJI = re.compile(r"\d{4}_[a-z0-9_]+")


def _z_wpisem_migracji(sql: str, wersja: str) -> str:
    """Skrypt migracji z `INSERT INTO schema_migrations` w TEJ SAMEJ
    transakcji co jego zmiany: awaria nie zostawia migracji zastosowanej,
    ale niezapisanej (powtórka `ALTER TABLE ADD COLUMN` padałaby na
    `duplicate column`), ani zapisanej bez zmian.

    Skrypt z własną transakcją (`BEGIN; ... COMMIT;`) dostaje wpis tuż przed
    OSTATNIM `COMMIT;`. Skrypt bez niej jest owijany w `BEGIN; ... COMMIT;`,
    chyba że przełącza `PRAGMA foreign_keys` — ten PRAGMA w transakcji nic
    nie robi, więc taki skrypt dostaje wpis na końcu (jak dotąd)."""
    if not _WERSJA_MIGRACJI.fullmatch(wersja):
        raise ValueError(
            f"Nazwa migracji {wersja!r} nie ma postaci NNNN_nazwa (cyfry, małe litery, "
            "podkreślenia) — odmowa wstawienia jej do SQL."
        )
    wpis = f"INSERT INTO schema_migrations (wersja) VALUES ('{wersja}');\n"
    trafienia = list(_COMMIT_SKRYPTU.finditer(sql))
    if trafienia:
        poczatek = trafienia[-1].start()
        return sql[:poczatek] + wpis + sql[poczatek:]
    if _PRAGMA_KLUCZE_OBCE.search(sql):
        return sql + "\n" + wpis
    return f"BEGIN;\n{sql}\n{wpis}COMMIT;\n"


def migruj(conn: sqlite3.Connection, katalog: Path = MIGRACJE_DIR) -> list[str]:
    """Stosuje wszystkie migracje z `katalog`, których numeru jeszcze
    nie ma w `schema_migrations`. Zwraca listę zastosowanych w tym
    wywołaniu (nazwy plików bez rozszerzenia)."""
    zastosowane = zastosowane_migracje(conn)
    klucze_obce_przed = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    nowo_zastosowane: list[str] = []
    for plik in dostepne_migracje(katalog):
        wersja = plik.stem
        if wersja in zastosowane:
            continue
        sql = _z_wpisem_migracji(plik.read_text(encoding="utf-8"), wersja)
        try:
            conn.executescript(sql)
        except sqlite3.Error:
            # Migracja przebudowująca tabelę (np. 0047) wyłącza
            # `foreign_keys` i otwiera transakcję; błąd w środku nie może
            # zostawić połączenia z otwartą transakcją i z innym
            # `foreign_keys` niż przed migracją (PRAGMA nie działa w
            # transakcji, więc najpierw wycofanie).
            if conn.in_transaction:
                conn.rollback()
            conn.execute(f"PRAGMA foreign_keys = {int(klucze_obce_przed)}")
            raise
        nowo_zastosowane.append(wersja)
    # Migracja przebudowująca tabelę kończy się `PRAGMA foreign_keys = ON`
    # także na połączeniu, które zaczęło z OFF; po pętli wraca stan z początku.
    if conn.execute("PRAGMA foreign_keys").fetchone()[0] != int(klucze_obce_przed):
        conn.execute(f"PRAGMA foreign_keys = {int(klucze_obce_przed)}")
    return nowo_zastosowane


#: Jedyny sposób, żeby program NAPRAWDĘ założył nową, pustą bazę w miejscu,
#: gdzie widać ślady wcześniejszej pracy (eksporty i/albo kopie zapasowe) —
#: jawna, nazwana zgoda właściciela, ustawiana PRZY TYM URUCHOMIENIU, nigdy
#: domyślna ani zapisana na stałe (ten sam wzorzec co `ZMIENNA_DOPUSC_
# PRODUKCJE_W_TESTACH` wyżej)..
ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW = "ELICZYDLO_ZALOZ_NOWA_BAZE_MIMO_SLADOW"


class BazaZnikNietaError(RuntimeError):
    """Plik bazy nie istnieje, ale w katalogu eksportu albo w katalogu kopii
    zapasowych są ślady wcześniejszej pracy — to NIE wygląda na pierwsze
    uruchomienie, tylko na UTRATĘ pliku bazy (awaria dysku, pomyłkowe
    przeniesienie katalogu, literówka w `config.toml [sciezki]`).

    bez tego sprawdzenia `db.polacz` + `db.migruj`
    zakładały nową, pustą, w pełni zmigrowaną bazę w miejscu zniknionej —
    program startował NORMALNIE, z pustą, sprawną księgą, i nic nie
    krzyczało. Pusta księga pierwszego dnia pracy i pusta księga po
    utracie wyglądają na ekranie IDENTYCZNIE — właściciel nie miał żadnego
    powodu podejrzewać drugie, a gdyby zaczął w niej pracować, kopia
    przestałaby być czystym punktem odtworzenia."""


def zapewnij_baze_nie_zniknela(cfg: Konfiguracja, sciezka_bazy: Path) -> None:
    """Rzuca `BazaZnikNietaError`, gdy `sciezka_bazy` nie istnieje, ale są
    ślady wcześniejszej pracy — patrz docstring wyjątku.

    WOŁAĆ PRZED pierwszym `db.polacz(sciezka_bazy)` sesji: `sqlite3.
    connect` tworzy plik przy samym otwarciu połączenia, nawet bez
    żadnego zapisu, więc sprawdzenie PO `polacz` już nie zobaczy braku
    pliku — okno na wykrycie utraty jest wyłącznie PRZED pierwszym
    dotknięciem ścieżki.

    Dwa sygnały, oba czytane z `cfg`, nie z samego katalogu bazy — baza,
    eksport i kopie zapasowe mają w `config.toml` NIEZALEŻNE ścieżki:
      * `cfg.sciezka("eksport")` — eksport uruchamia się automatycznie po
        KAŻDEJ mutacji księgi (`uslugi.eksport.eksportuj_po_zmianie`), więc
        jakakolwiek wcześniejsza realna praca zostawia tu pliki.
      * katalog kopii zapasowych z `config.toml [backup]` — brakująca
        sekcja (świeża instalacja bez skonfigurowanego backupu jeszcze)
        NIE jest sama w sobie dowodem niczego, więc w tym wypadku liczy
        się wyłącznie sygnał z eksportu.

    Brak OBU sygnałów oznacza: świeże środowisko, bezpiecznie założyć nową
    bazę — dokładnie to dziś testują `scripts/zrzuty_gui.py` (kopiuje
    prawdziwą bazę PRZED startem, plik więc zawsze istnieje) i testy
    (`tmp_path` świeży, bez eksportu ani kopii) — nie mogą zacząć odmawiać
    i, zmierzone, nie zaczynają."""
    if sciezka_bazy.exists():
        return
    if os.environ.get(ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW) == "1":
        return

    try:
        katalog_eksportu: Path | None = cfg.sciezka("eksport")
    except KeyError:
        katalog_eksportu = None
    slady_eksportu = bool(
        katalog_eksportu is not None
        and katalog_eksportu.is_dir()
        and any(katalog_eksportu.iterdir())
    )

    # Odroczony: `core.backup` ciągnie się tylko dla tego jednego
    # sprawdzenia, niepotrzebny dla reszty tego modułu (ten sam wzorzec co
    # importy odroczone w `eliczydlo/__main__.py`).
    from eliczydlo.core import backup as core_backup

    pliki_kopii: tuple[Path, ...] = ()
    try:
        podkatalog_kopii = core_backup.katalog_zrzutow_lokalny(cfg)
    except core_backup.KonfiguracjaBackupuError:
        podkatalog_kopii = None
    if podkatalog_kopii is not None:
        katalog_kopii = cfg.katalog_glowny / podkatalog_kopii
        if katalog_kopii.is_dir():
            pliki_kopii = tuple(sorted(katalog_kopii.glob("eliczydlo-*.db")))

    if not slady_eksportu and not pliki_kopii:
        return  # brak śladów — świeże środowisko, bezpiecznie założyć nową bazę

    slady: list[str] = []
    if slady_eksportu:
        slady.append(f"  * katalog eksportu ({katalog_eksportu}) zawiera pliki")
    if pliki_kopii:
        slady.append(
            f"  * katalog kopii zapasowych zawiera {len(pliki_kopii)} plik(ów)"
        )
    opis_sladow = "\n".join(slady)

    if pliki_kopii:
        najnowszy = pliki_kopii[-1]
        wskazowka = (
            f"Najnowsza kopia: {najnowszy}\n"
            f"Sprawdź, czy się nadaje:\n"
            f'    python -m eliczydlo --config <config.toml> backup sprawdz --zrzut "{najnowszy}"\n'
            "Jeżeli sprawdzenie wypadnie dobrze, odtworzenie jest RĘCZNE — "
            "program celowo tego nie robi sam (patrz core/backup.py):\n"
            f'    copy "{najnowszy}" "{sciezka_bazy}"'
        )
    else:
        wskazowka = (
            "Katalog kopii zapasowych NIE zawiera żadnego pliku bazy (albo "
            "backup nie jest jeszcze skonfigurowany) — nie ma z czego "
            "odtworzyć automatycznie. Sprawdź najpierw, czy plik bazy nie "
            "leży po prostu gdzie indziej (przeniesiony katalog, literówka "
            "w config.toml [sciezki] baza_danych), zanim uznasz go za "
            "utracony na dobre."
        )

    raise BazaZnikNietaError(
        f"BAZA NIE ISTNIEJE pod ścieżką: {sciezka_bazy}\n"
        "Jednocześnie widać ślady wcześniejszej pracy:\n"
        f"{opis_sladow}\n"
        "To wygląda na UTRATĘ pliku bazy (awaria dysku, pomyłkowe "
        "przeniesienie katalogu, literówka w ścieżce), NIE na pierwsze "
        "uruchomienie — program ODMAWIA założenia w tym miejscu nowej, "
        "pustej bazy.\n\n"
        f"{wskazowka}\n\n"
        "Jeśli to NAPRAWDĘ jest pierwsze uruchomienie na tym komputerze (np. "
        "ślady wyżej pochodzą z przeniesionego/skopiowanego katalogu, nie z "
        "tej instalacji) i świadomie chcesz zacząć od pustej księgi, ustaw "
        "JAWNIE, tylko na to jedno uruchomienie:\n"
        f"    {ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW}=1"
    )


#: Furtka jawna, ten sam wzorzec co `ZMIENNA_ZALOZ_NOWA_BAZE_MIMO_SLADOW`
# wyżej — jedyny sposób, żeby STARSZA wersja programu
#: otworzyła bazę NOWSZĄ niż migracje, które ta wersja zna. Ustawiana
#: PRZY TYM URUCHOMIENIU, nigdy domyślna ani zapisana na stałe: furtka
#: trwała byłaby gorsza niż brak sprawdzenia — właściciel włączyłby ją
#: raz przy pierwszej odmowie i już nigdy by się nie dowiedział o kolejnej,
# prawdziwej..
ZMIENNA_OTWORZ_NOWSZA_BAZE_MIMO_TO = "ELICZYDLO_OTWORZ_NOWSZA_BAZE_MIMO_TO"


class BazaNowszaNizProgramError(RuntimeError):
    """`schema_migrations` bazy zawiera migracje, których NIE MA wśród
    plików migracji tej instalacji programu — baza jest NOWSZA niż
    program, który próbuje ją otworzyć.

    baza STARSZA niż program jest sytuacją normalną —
    `migruj` ją dogoni, nic nie ma prawa się odezwać. Problemem jest
    wyłącznie odwrotność: program cofnięty (albo nie zaktualizowany) wobec
    bazy, którą ktoś już zaktualizował. `db.migruj` sam tego nigdy nie
    sprawdza — dogania bazę o migracje, których jej brakuje, i milczy o
    migracjach zastosowanych, których nie rozpoznaje, bo z jego
    perspektywy nie ma się do czego odnieść. Skutek: stara wersja otwiera
    schemat, którego nie rozumie. W najlepszym razie operacja na
    nieznanej tabeli/kolumnie od razu rzuci wyjątkiem silnika bazy; w
    najgorszym — zapisze niekompletny wiersz, bo nie wie o kolumnie, którą
    nowsza wersja już wymaga. Migracja 0029 (`core/migrations/
    0029_wplata_vat.sql`) niesie w komentarzu opis dokładnie takiej
    pomyłki, zanim trafiła do programu — dowód, że
    ryzyko przebudowy tabeli jest realne, nie teoretyczne.

    Rozstrzygnięcie ODMOWA, nie ostrzeżenie: ten sam powód co `BazaZnikNietaError`
    wyżej — zapis starą wersją do nowszego schematu może uszkodzić
    dane po cichu, a właściciel nie ma jak tego zauważyć w danym
    momencie, tylko później, na zepsutej księdze. Ostrzeżenie, które można
    przewinąć bez konsekwencji, jest w tym programie już regułą (m.in.
    białą listę kontrahenta), tam gdzie skutek błędnej decyzji da się
    cofnąć albo zauważyć od razu. Tu się nie da — SQLite nie ma
    transakcji obejmującej „otwarcie programu", więc błędny zapis zostaje.
    Właściciel MOŻE mieć uzasadniony powód, żeby jednak uruchomić starszą
    wersję (np. diagnostyka, porównanie zachowania) — dlatego odmowa ma
    jawną furtkę (`ZMIENNA_OTWORZ_NOWSZA_BAZE_MIMO_TO`), nie jest ślepą
    ścianą."""


def zapewnij_baze_nie_wyprzedzila_programu(
    conn: sqlite3.Connection, katalog: Path = MIGRACJE_DIR
) -> None:
    """Rzuca `BazaNowszaNizProgramError`, gdy `conn` ma zastosowane
    migracje, których nie ma wśród plików w `katalog` (migracje TEJ
    instalacji programu) — patrz docstring wyjątku.

    WOŁAĆ PO `db.migruj(conn)`, nie przed: `migruj` musi najpierw
    dogonić bazę o migracje, które są jej znane, ale jeszcze
    niezastosowane (przypadek normalny — baza starsza niż program).
    Dopiero to, co ZOSTAJE w `schema_migrations` PO migracji, a nadal nie
    ma odpowiednika na dysku, jest dowodem, że baza wyprzedza program."""
    if os.environ.get(ZMIENNA_OTWORZ_NOWSZA_BAZE_MIMO_TO) == "1":
        return

    zastosowane = zastosowane_migracje(conn)
    dostepne = {plik.stem for plik in dostepne_migracje(katalog)}
    nieznane = sorted(zastosowane - dostepne)
    if not nieznane:
        return

    raise BazaNowszaNizProgramError(
        f"BAZA JEST NOWSZA NIŻ TA INSTALACJA PROGRAMU — {len(nieznane)} "
        "zastosowanych migracji nie ma wśród migracji, które zna ta "
        "wersja:\n"
        + "\n".join(f"  * {wersja}" for wersja in nieznane)
        + "\n\n"
        "To NIE jest normalna sytuacja bazy starszej niż program (tę "
        "migracje same by dogoniły) — to jest odwrotność: ktoś (albo Ty, "
        "na innym komputerze) już otwierał tę bazę NOWSZĄ wersją programu. "
        "Zapis tą, starszą wersją do schematu, którego nie rozumie, może "
        "uszkodzić dane bez żadnego ostrzeżenia w danej chwili — dowiesz "
        "się dopiero później, na zepsutej księdze.\n\n"
        "Zainstaluj wersję programu co najmniej tak nową, jak ta, która "
        "ostatnio otwierała tę bazę.\n\n"
        "Jeśli mimo to świadomie chcesz otworzyć bazę tą wersją (np. do "
        "diagnostyki, nie do zapisu), ustaw JAWNIE, tylko na to jedno "
        "uruchomienie:\n"
        f"    {ZMIENNA_OTWORZ_NOWSZA_BAZE_MIMO_TO}=1"
    )


def wymagany_lastrowid(cur: sqlite3.Cursor) -> int:
    """`sqlite3.Cursor.lastrowid` jest typowane jako `int | None` (brak
    ostatniego INSERT-u albo kursor nie dotyczy INSERT-a) — po udanym
    INSERT do tabeli z `INTEGER PRIMARY KEY AUTOINCREMENT` faktycznie
    zawsze jest to `int`, ale typ tego nie gwarantuje. Sprawdzenie tu,
    jawnie, zamiast zakładać w każdym miejscu wywołania osobno (albo
    tłumić `# type: ignore`) — błąd wychodzi tu, z jasnym komunikatem,
    zamiast wywrócić program w nieoczywistym miejscu dalej w kodzie,
    gdy `None` trafi tam, gdzie oczekiwany jest identyfikator wiersza."""
    if cur.lastrowid is None:
        raise RuntimeError(
            "cursor.lastrowid is None po INSERT — nieoczekiwany stan "
            "połączenia SQLite (transakcja się nie wykonała albo kursor "
            "nie dotyczy operacji INSERT)."
        )
    return cur.lastrowid

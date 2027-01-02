"""Zapis pliku: wiersz w tabeli `plik` w transakcji usługi, a plik na dysku po jej zatwierdzeniu.

Błąd dysku nie cofa wpisu w księdze. Treść trafia wtedy do `plik_oczekujacy`, skąd da się ją
zapisać ponownie.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import (
    granica_wpisow,
    po_zatwierdzeniu,
    przed_zatwierdzeniem,
    transakcja,
    wymagaj_aktywnej,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ZapisanyPlik:
    id: int
    klucz: str


def zapisz_plik(
    conn: sqlite3.Connection,
    plik: Plik,
    katalog: Path,
    *,
    id_polecenia: str,
    teraz: datetime,
) -> ZapisanyPlik:
    """Zapisuje plik w bieżącym bloku. Wpis polecenia `id_polecenia` musi powstać w tym bloku, po tym wywołaniu.

    Wpis z wcześniejszego zatwierdzenia tego numeru polecenia się nie liczy.
    Bez wpisu w tym bloku blok się wycofuje razem z plikiem, także gdy plik jest już na dysku.
    """
    wymagaj_aktywnej(conn, "zapisz_plik")
    sha256 = hashlib.sha256(plik.tresc).hexdigest()
    utworzono = chwila_utc(teraz)
    # Liczy się wpis o numerze większym od granicy bloku, czyli dopisany w tym bloku, przed albo po tym wywołaniu.
    # Starszy wpis tego numeru polecenia to już zatwierdzona księga i nie może zastąpić wpisu bloku.
    granica = granica_wpisow(conn)
    istniejacy: tuple[int, str, str | None] | None = conn.execute(
        "SELECT id, klucz, sciezka FROM plik WHERE sha256 = ?", (sha256,)
    ).fetchone()
    if istniejacy is not None:
        # Ta sama treść to ten sam wiersz. Sam wiersz nie dowodzi jednak, że bajty są na dysku, więc gdy pliku
        # brak albo czeka na zapis, zapis ponawia się w tym poleceniu, a wiersz oczekujący wiąże się z jego wpisem.
        plik_id, klucz, sciezka_zapisana = istniejacy
        if sciezka_zapisana is None:
            # Wiersz przeniesiony nie ma ścieżki, a wyzwalacz nie pozwala jej dopisać.
            raise RuntimeError(
                f"Wiersz plik o id {plik_id} z przeniesienia ma skrót bez ścieżki, "
                "więc nie da się zapisać jego treści."
            )
        sciezka_istniejaca = Path(sciezka_zapisana)
        if not sciezka_istniejaca.is_file() or _czeka_na_zapis(conn, sciezka_istniejaca):
            przed_zatwierdzeniem(
                conn,
                lambda: _zapisz_oczekujacy(conn, id_polecenia, granica, sciezka_istniejaca, plik.tresc, utworzono),
            )
            po_zatwierdzeniu(
                conn,
                lambda: _zapisz_na_dysku(conn, plik.tresc, sciezka_istniejaca),
            )
        else:
            # Plik jest na dysku, więc nic nie zapisujemy, ale brak wpisu w tym bloku i tak wycofa blok.
            przed_zatwierdzeniem(conn, lambda: _potwierdz_wpis(conn, id_polecenia, granica))
        return ZapisanyPlik(id=plik_id, klucz=klucz)
    klucz = secrets.token_hex(16)
    sciezka = katalog / klucz
    kursor = conn.execute(
        "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, sha256, rozmiar, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (klucz, plik.nazwa, plik.typ_mime, str(sciezka), sha256, len(plik.tresc), utworzono),
    )
    nowe_id = kursor.lastrowid
    if nowe_id is None:
        raise RuntimeError("SQLite nie zwrócił numeru zapisanego pliku.")
    # Wiersz czekający powstaje przed zatwierdzeniem, bo wpis dziennika tego polecenia dopiero wtedy jest w bloku.
    # Treść siedzi w bazie w tej samej transakcji co wpis, więc przerwanie przed zapisem na dysku nie gubi pliku.
    przed_zatwierdzeniem(
        conn,
        lambda: _zapisz_oczekujacy(conn, id_polecenia, granica, sciezka, plik.tresc, utworzono),
    )
    # Dysk idzie dopiero po zatwierdzeniu, żeby zapis pliku nie wycofywał księgi.
    po_zatwierdzeniu(
        conn,
        lambda: _zapisz_na_dysku(conn, plik.tresc, sciezka),
    )
    return ZapisanyPlik(id=nowe_id, klucz=klucz)


def pliki_oczekujace(conn: sqlite3.Connection, id_polecenia: str) -> tuple[str, ...]:
    wiersze: list[tuple[str]] = conn.execute(
        "SELECT po.sciezka FROM plik_oczekujacy po "
        "JOIN dziennik_zdarzen dz ON dz.id = po.dziennik_id "
        "WHERE dz.id_polecenia = ? ORDER BY po.id",
        (id_polecenia,),
    ).fetchall()
    return tuple(sciezka for (sciezka,) in wiersze)


def plik_po_kluczu(conn: sqlite3.Connection, klucz: str) -> tuple[str, str, str | None] | None:
    """Nazwa, typ MIME i ścieżka pliku o tym kluczu albo `None`, gdy firma go nie ma."""
    wiersz: tuple[str, str, str | None] | None = conn.execute(
        "SELECT nazwa, typ_mime, sciezka FROM plik WHERE klucz = ?", (klucz,)
    ).fetchone()
    return wiersz


def _zapisz_oczekujacy(
    conn: sqlite3.Connection, id_polecenia: str, granica: int, sciezka: Path, tresc: bytes, utworzono: str
) -> None:
    kursor = conn.execute(
        "INSERT INTO plik_oczekujacy (dziennik_id, sciezka, bajty, utworzono) VALUES (?, ?, ?, ?)",
        (_ostatni_wpis(conn, id_polecenia, granica), str(sciezka), tresc, utworzono),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił numeru oczekującego pliku.")


def _potwierdz_wpis(conn: sqlite3.Connection, id_polecenia: str, granica: int) -> None:
    _ostatni_wpis(conn, id_polecenia, granica)


def _czeka_na_zapis(conn: sqlite3.Connection, sciezka: Path) -> bool:
    wiersz = conn.execute(
        "SELECT 1 FROM plik_oczekujacy WHERE sciezka = ? LIMIT 1", (str(sciezka),)
    ).fetchone()
    return wiersz is not None


def _zapisz_na_dysku(conn: sqlite3.Connection, tresc: bytes, sciezka: Path) -> None:
    try:
        _zapisz(tresc, sciezka)
    except OSError as blad:
        # Wiersz czeka w `plik_oczekujacy`, bo jego zapis w tej samej transakcji już przeszedł. Ponowienie zapisu
        # to operacja, której ta część programu jeszcze nie ma, więc wiersz zostaje, a przyczyna idzie do logu.
        log.warning("Zapis pliku %s nie powiódł się, plik czeka w plik_oczekujacy: %s", sciezka, blad)
        return
    try:
        with transakcja(conn):
            # Po zapisie znika każdy wiersz pod tą ścieżką, także z wcześniejszego polecenia, które też czekało.
            conn.execute("DELETE FROM plik_oczekujacy WHERE sciezka = ?", (str(sciezka),))
    except sqlite3.Error as blad:
        # Zapis na dysku się udał, a wiersz został. Ponowny zapis napisze ten sam plik i wtedy go usunie.
        # Wyjątek tutaj poszedłby po zatwierdzonej księdze, więc przerwałby polecenie, które już się dokonało.
        log.warning("Plik %s jest na dysku, ale wiersz plik_oczekujacy nie został usunięty: %s", sciezka, blad)


def _zapisz(tresc: bytes, sciezka: Path) -> None:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    roboczy = sciezka.with_name(sciezka.name + ".tmp")
    # Plik roboczy i zmiana nazwy sprawiają, że czytający nigdy nie widzi połowy pliku.
    try:
        roboczy.write_bytes(tresc)
        roboczy.replace(sciezka)
    except OSError:
        # Przy pełnym dysku zostaje urwany plik roboczy, którego nikt nie czyta, więc usuwamy go od razu
        roboczy.unlink(missing_ok=True)
        raise


def _ostatni_wpis(conn: sqlite3.Connection, id_polecenia: str, granica: int) -> int:
    wiersz: tuple[int | None] = conn.execute(
        "SELECT MAX(id) FROM dziennik_zdarzen WHERE id_polecenia = ? AND id > ?", (id_polecenia, granica)
    ).fetchone()
    if wiersz[0] is None:
        # Plik bez wpisu w tym bloku to błąd programu. Wpis z wcześniejszego zatwierdzenia nie wystarcza,
        # bo blok z plikiem ma się wtedy wycofać razem z księgą.
        raise ValueError(f"Brak wpisu dziennika dla polecenia {id_polecenia}.")
    return wiersz[0]

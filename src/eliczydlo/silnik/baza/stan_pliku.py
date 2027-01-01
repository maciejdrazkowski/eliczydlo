"""Stan bazy firmy przed otwarciem strony: czy czeka na aktualizację albo trafia na ekran awaryjny.

Strona nie zna kodów SQLite, więc sprawdzenie pliku zostaje tutaj, a strona dostaje tylko stan.
"""

from __future__ import annotations

import sqlite3
from enum import Enum, auto
from pathlib import Path

from eliczydlo.silnik.baza import oczekujace_migracje, otworz
from eliczydlo.silnik.baza.kopia import katalog_kopii_firmy
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy

# Kody SQLite z `sqlite3.Error.sqlite_errorcode & 0xFF`: zajęta, uszkodzona.
_SQLITE_ZAJETA = frozenset({5, 6})
_SQLITE_USZKODZONA = frozenset({11, 26})


class StanBazy(Enum):
    AKTUALNA = auto()
    DO_AKTUALIZACJI = auto()
    AWARIA = auto()


def stan_bazy(plik: Path) -> StanBazy:
    """Bada bazę tylko do odczytu. Zajęta, uszkodzona, nowsza albo nieotwieralna baza to awaria.

    Inny błąd SQLite nie jest rozpoznany, więc idzie dalej jako wyjątek programu.
    """
    try:
        conn = otworz(plik, tylko_odczyt=True)
    except sqlite3.Error:
        return StanBazy.AWARIA
    try:
        oczekuje = oczekujace_migracje(conn)
    except sqlite3.Error as blad:
        if blad.sqlite_errorcode & 0xFF in _SQLITE_ZAJETA | _SQLITE_USZKODZONA:
            return StanBazy.AWARIA
        raise
    except Odmowa:
        # Baza nowsza niż program albo za stara biblioteka SQLite: nie wolno jej aktualizować.
        return StanBazy.AWARIA
    finally:
        conn.close()
    return StanBazy.DO_AKTUALIZACJI if oczekuje else StanBazy.AKTUALNA


def powod_bazy(baza: Path, config: Path) -> OpisOdmowy | None:
    """Stan pliku nowych ksiąg dla strony: `None`, gdy można pracować, inaczej przyczyna i rada.

    Błędy SQLite kończą się tutaj, bo strona nie zna ich kodów. Nie wychodzą jako wyjątek.
    """
    if not baza.is_file():
        return Odmowa(
            kod="firma.brak_pliku",
            komunikat="Firma nie ma pliku ksiąg.",
            co_dalej="Sprawdź, czy katalog firmy jest na miejscu, albo załóż firmę od nowa.",
        ).opis()
    try:
        conn = otworz(baza, tylko_odczyt=True)
    except sqlite3.Error as blad:
        return _opis_nieotwieralnej(blad, config)
    try:
        oczekuje = oczekujace_migracje(conn)
    except Odmowa as blad:
        # Nowsza baza albo za stara biblioteka SQLite: program nie może jej dotykać
        return blad.opis()
    except sqlite3.Error as blad:
        return _opis_nieotwieralnej(blad, config)
    finally:
        conn.close()
    if oczekuje:
        return Odmowa(
            kod="baza.do_aktualizacji",
            komunikat="Księgi czekają na aktualizację bazy. Nic nie wykonano.",
            co_dalej=f'Zrób kopię i zaktualizuj bazę poleceniem `eliczydlo rdzen baza-aktualizuj --config "{config}"`.',
        ).opis()
    return None


def _opis_nieotwieralnej(blad: sqlite3.Error, config: Path) -> OpisOdmowy:
    if blad.sqlite_errorcode & 0xFF in _SQLITE_USZKODZONA:
        return Odmowa(
            kod="baza.uszkodzona",
            komunikat="Baza firmy jest uszkodzona. Nic nie wykonano.",
            co_dalej=(
                f"Przywróć bazę z najnowszej kopii z katalogu {katalog_kopii_firmy(config)}. "
                "Uszkodzony plik zostaw do wglądu."
            ),
        ).opis()
    return Odmowa(
        kod="baza.nieotwieralna",
        komunikat="Nie da się otworzyć bazy firmy. Nic nie wykonano.",
        co_dalej="Poczekaj, aż inny proces skończy, i odśwież stronę. Jeśli problem wraca, sprawdź prawa do pliku firmy.",
    ).opis()

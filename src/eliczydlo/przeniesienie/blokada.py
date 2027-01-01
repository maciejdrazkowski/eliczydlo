"""Wyłączny dostęp do pliku SQLite na czas przełączenia i cofnięcia.

Blokada zapada dopiero przy pierwszym odczycie, więc otwarcie od razu go wykonuje. Połączenie
nie przepisuje `-wal` przy zamknięciu: stary program ma zobaczyć swój wpis w `-wal` i wywołać alarm.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from eliczydlo.operacje.blokada import brak_prawa_zapisu
from eliczydlo.silnik import baza
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import zajeta
from eliczydlo.stan_firmy import napraw_znacznik, sciezka_nowej

KOD_BAZA_W_UZYCIU = "przeniesienie.baza_w_uzyciu"


def zablokuj(plik: Path) -> sqlite3.Connection:
    """Otwiera istniejący plik z wyłącznym dostępem. Inne połączenie dostaje `baza_w_uzyciu`.

    Zajętość daje tę odmowę. Katalog bez prawa zapisu daje odmowę z ścieżką katalogu, bo SQLite zgłasza go
    jako błąd wejścia-wyjścia. Inne błędy SQLite (uszkodzony plik, pełny dysk) idą dalej bez zmiany,
    a połączenie zostaje zamknięte.
    """
    conn = baza.otworz_wylacznie(plik)
    try:
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        conn.execute("PRAGMA locking_mode = EXCLUSIVE")
        conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    except sqlite3.Error as blad:
        conn.close()
        if zajeta(blad):
            raise Odmowa(
                kod=KOD_BAZA_W_UZYCIU,
                komunikat=f"Stara baza jest w użyciu: {blad}.",
                co_dalej="Zamknij stary program i pozostałe połączenia do tej firmy, a potem uruchom przełączenie ponownie.",
            ) from blad
        if not os.access(plik.parent, os.W_OK):
            raise brak_prawa_zapisu(plik.parent) from blad
        raise
    return conn


def uzupelnij_znacznik(stara: Path) -> None:
    """Dopisuje znacznik `przelaczono`, gdy firma jest w nowych księgach, ale znacznika brakuje albo mówi `cofnieto`.

    Bez nowego pliku nic nie robi, bo wtedy firma jest w starym programie albo przejście jest w toku, a znacznik
    `przelaczono` zamieniłby ją w ZAGUBIONA. Przejście i cofnięcie trzymają blokadę starej bazy od jej
    zablokowania do zwolnienia, a zmiana nazwy nowego pliku dzieje się pod tą blokadą. Stan pliku sprawdza się
    więc dopiero pod blokadą: wtedy nie może się zmienić w trakcie zapisu.

    Pomija zapis tylko wtedy, gdy baza jest zajęta. Inne odmowy i błędy SQLite idą do wołającego.
    """
    if not stara.exists():
        # Bez starej bazy żadne przejście nie może ruszyć, bo każde zaczyna się od jej zablokowania.
        if sciezka_nowej(stara).exists():
            napraw_znacznik(stara)
        return
    try:
        polaczenie = zablokuj(stara)
    except Odmowa as blad:
        if blad.kod != KOD_BAZA_W_UZYCIU:
            raise
        return
    try:
        if sciezka_nowej(stara).exists():
            napraw_znacznik(stara)
    finally:
        polaczenie.close()


def uzupelnij_znacznik_otwarcia(stara: Path) -> None:
    """`uzupelnij_znacznik` dla otwarcia firmy: błąd SQLite wychodzi jako `Odmowa`, którą otwarcie zapisuje w dzienniku.

    Przełączenie woła `uzupelnij_znacznik` wprost, więc jego błąd dochodzi tam bez zmiany.
    """
    try:
        uzupelnij_znacznik(stara)
    except sqlite3.Error as blad:
        raise Odmowa(
            kod="przeniesienie.znacznik_nieuzupelniony",
            komunikat=str(blad),
            co_dalej="Sprawdź, czy plik bazy firmy nie jest uszkodzony i czy można do niego zapisywać, a potem otwórz firmę ponownie.",
        ) from blad

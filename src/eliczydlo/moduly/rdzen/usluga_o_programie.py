"""Usługa ekranu „O programie”: wersja, miejsca danych i logów oraz odmowa, gdy folderu nie ma. Nic nie zapisuje."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from eliczydlo.moduly.rdzen.dane_o_programie import MiejsceBazy, OProgramie, PokazOProgramie
from eliczydlo.moduly.rdzen.usluga_wersja import na_serwerze, wersja_programu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa

KODY_ODMOW: tuple[str, ...] = ("rdzen.katalog_brak",)

# Na serwerze logi idą do dziennika systemowego, więc nie ma folderu, który program mógłby otworzyć
_LOGI_NA_SERWERZE = "dziennik systemowy (journalctl)"
MIEJSCA: tuple[str, ...] = ("dane", "ustawienia", "logi")


def o_programie(k: Kontekst, p: PokazOProgramie) -> OProgramie:
    miejsce = miejsce_bazy(k)
    serwer = na_serwerze(k.config)
    katalog_logow_tekst = _LOGI_NA_SERWERZE if serwer else str(katalog_logow(sys.platform, os.environ))
    return OProgramie(
        wersja=wersja_programu(),
        katalog_danych=str(miejsce.sciezka.parent),
        plik_ustawien=str(k.config),
        katalog_logow=katalog_logow_tekst,
        baza=str(miejsce.sciezka),
        rozmiar_bazy=miejsce.rozmiar,
        mozna_otworzyc=not serwer,
    )


def miejsce_bazy(k: Kontekst) -> MiejsceBazy:
    sciezka = _sciezka_bazy(k)
    rozmiar = sciezka.stat().st_size
    wal = sciezka.with_name(sciezka.name + "-wal")
    if wal.is_file():
        rozmiar += wal.stat().st_size
    wolne = shutil.disk_usage(sciezka.parent).free
    return MiejsceBazy(sciezka=sciezka, rozmiar=rozmiar, wolne=wolne)


def katalog_logow(system: str, srodowisko: Mapping[str, str]) -> Path:
    # Ten sam wybór co katalog stanu okna, żeby ekran pokazywał ten sam folder, w którym okno zapisuje logi
    if system == "win32":
        return Path(srodowisko["LOCALAPPDATA"]) / "eliczydlo-okno"
    domowy = srodowisko.get("HOME", "")
    baza = srodowisko.get("XDG_STATE_HOME") or str((Path(domowy) if domowy else Path.home()) / ".local" / "state")
    return Path(baza) / "eliczydlo"


def katalog_miejsca(k: Kontekst, miejsce: str) -> Path:
    """Folder, który otwiera przycisk ekranu. Nieistniejący folder to odmowa, nie otwarcie pustego miejsca."""
    if miejsce == "dane":
        sciezka = miejsce_bazy(k).sciezka.parent
    elif miejsce == "ustawienia":
        sciezka = k.config.parent
    elif miejsce == "logi":
        sciezka = katalog_logow(sys.platform, os.environ)
    else:
        raise ValueError(f"Nieznane miejsce programu: {miejsce}.")
    if not sciezka.is_dir():
        raise Odmowa(
            kod="rdzen.katalog_brak",
            komunikat="Tego folderu nie ma na dysku.",
            co_dalej="Sprawdź ścieżkę w pliku ustawień.",
        )
    return sciezka


def _sciezka_bazy(k: Kontekst) -> Path:
    # Ścieżkę pliku głównej bazy podaje SQLite, bo tak jest w otwartym połączeniu, a nie w configu
    for _, nazwa, plik in k.conn.execute("PRAGMA database_list"):
        if nazwa == "main":
            if not plik:
                raise ValueError("Baza firmy nie ma pliku na dysku.")
            return Path(plik)
    raise ValueError("Połączenie nie ma bazy main.")

"""Operacje na plikach wynikowych, wspólne dla usług (deklaracje, KEDU)."""

from __future__ import annotations

import contextlib
import os
import uuid
from pathlib import Path


def oznacz_plik_nieaktualny(sciezka: Path, *, nadpisz_poprzedni: bool = True) -> Path | None:
    """Zmienia nazwę istniejącego pliku na `<nazwa>.nieaktualny`. Zwraca
    nową ścieżkę albo `None`, gdy pliku nie było. Gdy `nazwa.nieaktualny`
    już jest: `nadpisz_poprzedni=True` nadpisuje go, a `False` wybiera
    pierwszą wolną nazwę `<nazwa>.nieaktualny.2`, `.3`, … i niczego nie
    gubi. Inne błędy systemu plików (np. plik otwarty w innym programie)
    wychodzą jako `OSError` — łapie je wołający."""
    nieaktualny = sciezka.with_name(sciezka.name + ".nieaktualny")
    if not nadpisz_poprzedni:
        numer = 2
        while nieaktualny.exists():
            nieaktualny = sciezka.with_name(f"{sciezka.name}.nieaktualny.{numer}")
            numer += 1
    try:
        os.replace(sciezka, nieaktualny)
    except FileNotFoundError:
        return None
    return nieaktualny


def zapisz_atomowo(sciezka: Path, bajty: bytes) -> None:
    """Zapisuje plik tak, że czytelnik widzi albo stary plik, albo nowy.

    Bajty idą do pliku tymczasowego w tym samym katalogu, są fsyncowane i
    dopiero wtedy `os.replace` podmienia cel. Padnięcie w połowie zostawia
    cel nietknięty, a plik tymczasowy jest usuwany. Nazwa tymczasowa ma losową
    część, więc dwa zapisy tego samego celu nie depczą sobie po tymczasowym.
    Plik zakłada się z uprawnieniami z umask, tak jak zwykły zapis.

    Na Windows `os.replace` pada, gdy cel jest otwarty w innym programie
    (np. XML w Excelu). Wyjątek `OSError` leci do wołającego, a poprzedni plik
    zostaje."""
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    tymczasowy = sciezka.with_name(f".{sciezka.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tymczasowy.open("xb") as f:
            f.write(bajty)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise

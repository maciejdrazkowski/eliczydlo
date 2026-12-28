"""Operacje na plikach wynikowych, wspólne dla usług (deklaracje, KEDU, eksporty CSV)."""

from __future__ import annotations

import contextlib
import csv
import os
import re
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any, TextIO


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


def zapisz_atomowo(sciezka: Path, bajty: bytes, *, tryb: int | None = None) -> None:
    """Zapisuje plik tak, że czytelnik widzi albo stary plik, albo nowy.

    `tryb` (prawa, np. `0o600`) ustawia się na pliku tymczasowym PRZED podmianą: plik nigdy nie pojawia się
    z prawami z umask procesu i błąd praw nie zostawia zmienionej treści.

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
            if tryb is not None:
                # Tryb przed zapisem treści: plik z sekretem nie bywa chwilę czytelny z umask.
                os.chmod(tymczasowy, tryb)
            f.write(bajty)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tymczasowy, sciezka)
    except BaseException:
        with contextlib.suppress(OSError):
            tymczasowy.unlink(missing_ok=True)
        raise


#: Komórka zaczynająca się od tych znaków arkusz (Excel, LibreOffice) bierze za formułę.
#: Tabulator i CR to znane obejścia tej samej reguły, więc wchodzą na listę.
_ZNAKI_FORMUL = ("=", "+", "-", "@", "\t", "\r")

#: Kwota zapisana przez program (`str(Decimal)`), także ujemna. Nie jest formułą,
#: więc zostaje bez apostrofu; `-2+3` albo `-cmd` już nie pasuje i apostrof dostaje.
_KWOTA = re.compile(r"-?\d+(\.\d+)?")


def bezpieczna_komorka(wartosc: object) -> object:
    """Tekst, który arkusz wykonałby jako formułę, dostaje na początku apostrof.

    Dotyczy wyłącznie napisów: liczby i daty przechodzą bez zmian. Tekst pochodzi
    często z zewnątrz (numer faktury z KSeF, nazwa kontrahenta z banku), a plik
    eksportu ma być czytany w arkuszu, więc nie wolno mu wykonać kodu po otwarciu."""
    if not isinstance(wartosc, str) or not wartosc.startswith(_ZNAKI_FORMUL):
        return wartosc
    if _KWOTA.fullmatch(wartosc):
        return wartosc
    return "'" + wartosc


class PisarzCsv:
    """`csv.writer` z `bezpieczna_komorka` w każdej komórce. Wszystkie eksporty CSV
    programu piszą przez ten pisarz, żeby reguła nie zależała od tego, który eksport
    ją pamięta."""

    def __init__(self, f: TextIO, **opcje: Any) -> None:
        self._pisarz = csv.writer(f, **opcje)

    def writerow(self, wiersz: Iterable[object]) -> None:
        self._pisarz.writerow([bezpieczna_komorka(komorka) for komorka in wiersz])

    def writerows(self, wiersze: Iterable[Iterable[object]]) -> None:
        for wiersz in wiersze:
            self.writerow(wiersz)


def pisarz_csv(f: TextIO, **opcje: Any) -> PisarzCsv:
    """Pisarz CSV dla eksportu do pliku. `opcje` przechodzą do `csv.writer`."""
    return PisarzCsv(f, **opcje)

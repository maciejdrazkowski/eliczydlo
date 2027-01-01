"""Koniec strony zamyka okno, a zamknięcie okna nie powtarza zniszczenia.

Uchwyt procesu strony i okno są atrapami. Zakończenie strony przez `POST /zakoncz` sprawdza
test_lokalna.py; tu sprawdzamy drugą połowę: okno znika, gdy strona się skończyła.

Okno pywebview ma `events.shown`, na które `_pilnuj_strony` czeka przed zamknięciem. Atrapa
ma go tak samo, a test sprawdza też, że brak `shown` nie blokuje zamknięcia powyżej limitu.
"""

from __future__ import annotations

import subprocess
import threading
import types
from typing import cast

import pytest

from eliczydlo.okno import ramka


class _OknoAtrapa:
    def __init__(self, pokazane: bool = True) -> None:
        self.zniszczone = 0
        self.events = types.SimpleNamespace(shown=threading.Event())
        if pokazane:
            self.events.shown.set()

    def destroy(self) -> None:
        self.zniszczone += 1


class _UchwytAtrapa:
    def __init__(self, kod: int) -> None:
        self.kod = kod

    def wait(self) -> int:
        return self.kod


def test_koniec_strony_zamyka_okno() -> None:
    okno = _OknoAtrapa()
    ramka._pilnuj_strony(
        cast("subprocess.Popen[str]", _UchwytAtrapa(0)),
        cast("ramka.Window", okno),
        threading.Event(),
    )
    assert okno.zniszczone == 1


def test_okno_zamkniete_przez_uzytkownika_nie_jest_niszczone_drugi_raz() -> None:
    okno = _OknoAtrapa()
    zamkniete = threading.Event()
    zamkniete.set()
    ramka._pilnuj_strony(
        cast("subprocess.Popen[str]", _UchwytAtrapa(0)),
        cast("ramka.Window", okno),
        zamkniete,
    )
    assert okno.zniszczone == 0


def test_koniec_strony_zamyka_okno_gdy_shown_nie_nadejdzie(monkeypatch: pytest.MonkeyPatch) -> None:
    # Okno nigdy się nie pokazało: wątek ma dojść do końca po limicie, a nie wisieć.
    monkeypatch.setattr(ramka, "LIMIT_POKAZANIA_OKNA_S", 0.05)
    okno = _OknoAtrapa(pokazane=False)
    ramka._pilnuj_strony(
        cast("subprocess.Popen[str]", _UchwytAtrapa(0)),
        cast("ramka.Window", okno),
        threading.Event(),
    )
    assert okno.zniszczone == 1
    assert not okno.events.shown.is_set()


def test_koniec_strony_czeka_na_pokazanie_okna() -> None:
    # Okno pokazuje się po chwili: zamknięcie przychodzi dopiero po `shown`, a nie przed nim.
    okno = _OknoAtrapa(pokazane=False)
    pokazanie = threading.Timer(0.1, okno.events.shown.set)
    pokazanie.start()
    ramka._pilnuj_strony(
        cast("subprocess.Popen[str]", _UchwytAtrapa(0)),
        cast("ramka.Window", okno),
        threading.Event(),
    )
    pokazanie.join()
    assert okno.events.shown.is_set()
    assert okno.zniszczone == 1

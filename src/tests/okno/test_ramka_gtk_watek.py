"""Okno GTK w ramce: komunikat i pytanie z wątku pobocznego (most `js_api`) idą do wątku głównego.

GTK to atrapa w `sys.modules`. Pętlę zdarzeń zastępuje kolejka, którą test opróżnia w wątku głównym,
tak jak robi to GTK. Dane są fikcyjne.
"""

from __future__ import annotations

import sys
import threading
import time
import types
from collections.abc import Callable
from typing import Any

import pytest

from eliczydlo.okno import ramka


@pytest.fixture
def gtk(monkeypatch: pytest.MonkeyPatch) -> tuple[list[tuple[str, bool]], list[Callable[[], bool]]]:
    """Zwraca (zdarzenia, kolejka). Zdarzenie to (nazwa, czy w wątku głównym)."""
    zdarzenia: list[tuple[str, bool]] = []
    kolejka: list[Callable[[], bool]] = []

    class MessageDialog:
        def __init__(self, **_pola: object) -> None:
            zdarzenia.append(("okno", threading.current_thread() is threading.main_thread()))

        def set_title(self, _tytul: str) -> None:
            pass

        def run(self) -> int:
            return int(gtk_ns.ResponseType.YES)

        def destroy(self) -> None:
            pass

    gtk_ns = types.SimpleNamespace(
        MessageDialog=MessageDialog,
        ButtonsType=types.SimpleNamespace(OK=1, YES_NO=2),
        MessageType=types.SimpleNamespace(INFO=1, QUESTION=2),
        ResponseType=types.SimpleNamespace(YES=-8),
    )
    repozytorium = types.ModuleType("gi.repository")
    repozytorium.Gtk = gtk_ns  # type: ignore[attr-defined]
    repozytorium.GLib = types.SimpleNamespace(idle_add=kolejka.append)  # type: ignore[attr-defined]
    gi = types.ModuleType("gi")
    gi.require_version = lambda *_argumenty: None  # type: ignore[attr-defined]
    gi.repository = repozytorium  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repozytorium)
    return zdarzenia, kolejka


def _z_watku_pobocznego(wywolanie: Callable[[], Any], kolejka: list[Callable[[], bool]]) -> tuple[list[Any], list[BaseException]]:
    wyniki: list[Any] = []
    bledy: list[BaseException] = []

    def cel() -> None:
        try:
            wyniki.append(wywolanie())
        except BaseException as blad:
            bledy.append(blad)

    watek = threading.Thread(target=cel, daemon=True)
    watek.start()
    koniec = time.monotonic() + 5
    # Pętla GTK działa w wątku głównym: wykonujemy to, co wątek poboczny zakolejkował przez GLib.idle_add.
    while watek.is_alive() and time.monotonic() < koniec:
        while kolejka:
            kolejka.pop(0)()
        time.sleep(0.01)
    watek.join(0.1)
    assert not watek.is_alive(), "wywołanie z wątku pobocznego nie wróciło"
    return wyniki, bledy


def test_komunikat_z_watku_pobocznego_tworzy_okno_w_watku_glownym(
    gtk: tuple[list[tuple[str, bool]], list[Callable[[], bool]]],
) -> None:
    zdarzenia, kolejka = gtk
    _wyniki, bledy = _z_watku_pobocznego(
        lambda: ramka._gtk_komunikat("eLiczydło", "Plik został zapisany."), kolejka
    )
    assert bledy == []
    # GTK tworzy okno tylko w wątku głównym, więc komunikat z mostu nie może go utworzyć sam.
    assert zdarzenia == [("okno", True)]


def test_wyjatek_dialogu_wraca_do_wolajacego_z_watku_pobocznego(
    gtk: tuple[list[tuple[str, bool]], list[Callable[[], bool]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    zdarzenia, kolejka = gtk
    wyjatek = RuntimeError("okno GTK nie działa")
    gtk_ns: Any = ramka._gtk()

    def run_z_bledem(_okno: object) -> int:
        raise wyjatek

    monkeypatch.setattr(gtk_ns.MessageDialog, "run", run_z_bledem)
    # Bez przekazania wyjątku wołający czekałby na odpowiedź bez końca.
    # Helper `_z_watku_pobocznego` ma limit czasu, więc wtedy test pada zamiast wisieć.
    wyniki, bledy = _z_watku_pobocznego(
        lambda: ramka._gtk_komunikat("eLiczydło", "Plik został zapisany."), kolejka
    )
    assert wyniki == []
    assert len(bledy) == 1
    assert bledy[0] is wyjatek
    assert zdarzenia == [("okno", True)]


def test_pytanie_z_watku_pobocznego_czeka_na_odpowiedz_z_watku_glownego(
    gtk: tuple[list[tuple[str, bool]], list[Callable[[], bool]]],
) -> None:
    zdarzenia, kolejka = gtk
    wyniki, bledy = _z_watku_pobocznego(
        lambda: ramka._gtk_pytanie("eLiczydło", "Otworzyć plik?"), kolejka
    )
    assert bledy == []
    assert wyniki == [True]
    assert zdarzenia == [("okno", True)]

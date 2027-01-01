"""Koniec strony zamyka okno, a zamknięcie okna nie powtarza zniszczenia (kontrakt FG, krok 5a).

Uchwyt procesu strony i okno są atrapami. Zakończenie strony przez `POST /zakoncz` sprawdza
test_lokalna.py; tu sprawdzamy drugą połowę: okno znika, gdy strona się skończyła.
"""

from __future__ import annotations

import subprocess
import threading
from typing import cast

from eliczydlo.okno import ramka


class _OknoAtrapa:
    def __init__(self) -> None:
        self.zniszczone = 0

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

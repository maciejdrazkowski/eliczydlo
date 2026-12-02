"""Wejście w operację warstwy usług.

Jedno miejsce, przez które przechodzi każda mutująca funkcja `uslugi/`,
zamiast dwóch linijek powtórzonych dwadzieścia razy. Robi dwie rzeczy i
tylko te dwie:

1. Sprawdza, że baza należy do podmiotu z koperty — inaczej odmawia.
2. Ustawia kopertę jako bieżącą, żeby `core.dziennik` mógł ostemplować
   wpisy `command_id`/`source`/`reason` bez przekazywania jej przez
   warstwy, które jej nie potrzebują.

Świadomie NIE otwiera transakcji. Zakres transakcji jest decyzją
konkretnej operacji (czasem obejmuje wywołanie sieciowe pomiędzy dwoma
zapisami, a wtedy musi być rozcięty na dwie) — schowanie go tutaj
odebrałoby tę decyzję i wróciłoby dokładnie do problemu, który 
naprawiał."""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager

from eliczydlo.core import podmiot
from eliczydlo.core.kontekst import Kontekst, ustaw


@contextmanager
def operacja(conn: sqlite3.Connection, kontekst: Kontekst) -> Generator[Kontekst]:
    podmiot.wymagaj_zgodny(conn, kontekst.entity_id)
    with ustaw(kontekst):
        yield kontekst

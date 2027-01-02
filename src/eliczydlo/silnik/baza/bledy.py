"""Zamiana odmowy z wyzwalacza bazy na `Odmowa`.

Wyzwalacz podaje powód jako `kod|zdanie`. Pozostałe błędy SQLite, na przykład naruszony
UNIQUE, nie mają tego kształtu, więc wracają jako None i zgłasza je wywołujący.
"""

from __future__ import annotations

import re
import sqlite3

from eliczydlo.silnik.odmowa import Odmowa

# Kod ma postać `obszar.powod`, np. `baza.storno_niezgodne`. Komunikaty SQLite nie mają tej postaci,
# więc bez dopasowania wzór odróżnia odmowę od obcego błędu.
_KOD = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")


def jako_odmowa(blad: sqlite3.IntegrityError) -> Odmowa | None:
    kod, znak, zdanie = str(blad).partition("|")
    if not znak or _KOD.fullmatch(kod) is None:
        return None
    # Tekst wyzwalacza to zdanie o tym, co się stało, i zdanie o tym, co dalej. Strona nie pokaże odmowy bez kroku dalej,
    # więc zdanie bez drugiego dostaje stałe: wyzwalacz nic nie zmienił.
    komunikat, sep, dalej = zdanie.partition(". ")
    if not sep:
        return Odmowa(kod=kod, komunikat=zdanie, co_dalej="Nic nie zmieniono.")
    return Odmowa(kod=kod, komunikat=f"{komunikat}.", co_dalej=dalej)

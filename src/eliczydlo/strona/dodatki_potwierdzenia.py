"""Dodatki do strony potwierdzenia: zdania i części, które pokazują skutki, ale nie zmieniają podglądu.

Zdania i części nie wchodzą do podglądu ani do skrótu, więc same nie blokują potwierdzenia.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.widok import CzescDanych


@dataclass(frozen=True, slots=True)
class Dodatek:
    zdania: tuple[str, ...] = ()
    czesci: tuple[CzescDanych, ...] = ()


@dataclass(frozen=True, slots=True)
class DodatekPotwierdzenia:
    operacja: str
    # Drugi argument to polecenie operacji; baza w `Kontekst` jest tylko do odczytu
    tresc: Callable[[Kontekst, object], Dodatek]


# Na start pusta; moduł dopisuje swój wpis
DODATKI: tuple[DodatekPotwierdzenia, ...] = ()


def dodatek_dla(klucz: str, k: Kontekst, polecenie: object) -> Dodatek:
    for wpis in DODATKI:
        if wpis.operacja == klucz:
            try:
                return wpis.tresc(k, polecenie)
            except Odmowa as odmowa:
                # Odmowa dodatku nie blokuje potwierdzenia, więc jej komunikat wchodzi do skutków jako zdanie
                return Dodatek(zdania=(odmowa.komunikat,))
    return Dodatek()

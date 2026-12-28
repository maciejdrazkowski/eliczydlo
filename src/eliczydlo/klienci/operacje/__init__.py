"""Rejestr opisów operacji: jedno miejsce z nazwą, zapisem, drogą cofnięcia i
podstawą każdej operacji, którą pokazują karty doradcy i paczka miesiąca.

Klucz to ścieżka polecenia CLI. Usługi nie czytają tego rejestru, bo używają
samych napisów kluczy, a rejestr należy do klientów."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from types import MappingProxyType

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.klienci import polecenia
from eliczydlo.klienci.operacje import bank, zakupy
from eliczydlo.klienci.operacje.model import OpisOperacji

__all__ = ["OpisOperacji", "operacja", "podglad", "wszystkie"]


def _zbuduj_rejestr(*grupy: tuple[OpisOperacji, ...]) -> Mapping[str, OpisOperacji]:
    rejestr: dict[str, OpisOperacji] = {}
    for grupa in grupy:
        for opis in grupa:
            # Powtórzony klucz zabiera jednoznaczność: program nie wie, która operacja obowiązuje.
            if opis.klucz in rejestr:
                raise ValueError(f"Powtórzony klucz operacji: {opis.klucz}.")
            rejestr[opis.klucz] = opis
    return MappingProxyType(rejestr)


_OPISY = _zbuduj_rejestr(zakupy.OPERACJE, bank.OPERACJE)


def operacja(klucz: str) -> OpisOperacji:
    opis = _OPISY.get(klucz)
    if opis is None:
        raise NieprawidloweDaneError(f"Nieznana operacja: {klucz}.", kod="operacje.nieznana")
    return opis


def wszystkie() -> tuple[OpisOperacji, ...]:
    return tuple(_OPISY.values())


def podglad(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    klucz: str,
    argumenty: Mapping[str, str],
    kontekst: Kontekst,
) -> object:
    opis = operacja(klucz)
    if opis.podglad is None:
        raise NieprawidloweDaneError(
            f"Operacja {opis.nazwa} nie ma podglądu.", kod="operacje.bez_podgladu"
        )
    funkcja = getattr(polecenia, opis.podglad)
    return funkcja(cfg, conn, **argumenty, kontekst=kontekst)

"""Dane sprawozdania o terminach zapłaty: odpowiedź użytkownika, polecenie zapisu i wynik reguły."""

from __future__ import annotations

from dataclasses import dataclass

from eliczydlo.silnik.podstawa import Termin


@dataclass(frozen=True, slots=True)
class DaneSprawozdania:
    # `None` znaczy, że odpowiedzi nie zapisano. Reguła nie zgaduje wtedy ani „tak”, ani „nie”.
    na_liscie: bool | None
    # Podmioty publiczne będące podmiotami leczniczymi i podmioty z art. 6 ustawy o działalności leczniczej są wyłączone.
    wylaczony: bool


@dataclass(frozen=True, slots=True)
class OznaczSprawozdanie:
    rok: int
    na_liscie: bool
    wylaczony: bool


@dataclass(frozen=True, slots=True)
class WynikSprawozdania:
    rok: int
    skladane: bool
    termin: Termin | None

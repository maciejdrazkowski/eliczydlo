"""Różnice od płac i składek CIT: podział wpłat na grupy, wiersze różnic i wynik zapisu.

Bez reguł i SQL. Dzień kosztu podaje `place.koszt_plac`, a usługa tylko dopasowuje do niego wiersze.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class PodzialSkladek:
    # Ile z wpłaty w terminie przypada na jedną grupę: miesiąc należności i rodzaj umowy.
    miesiac_naleznosci: Okres
    umowa_o_prace: bool
    oplacone_w_terminie: Decimal


@dataclass(frozen=True, slots=True)
class PropozycjaRoznicPlac:
    # Miesiąc wypłaty, czyli miesiąc DRA i klucz `okres` wpłat `zus_platnika`.
    miesiac: Okres
    # Pusty, gdy wpłaty nie trzeba dzielić. Pole formularza jest nieobowiązkowe, więc ma wartość domyślną.
    podzial: tuple[PodzialSkladek, ...] = ()


@dataclass(frozen=True, slots=True)
class WierszPlac:
    # Jedna część kwoty. `dzien_kosztu` to dzień, w którym kwota jest kosztem podatkowym, poza miesiącem ujęcia w księgach.
    # Gdy `dzien_kosztu` jest None, kwota nie została zapłacona i zostaje tylko w NKUP.
    opis: str
    dzien_ksiag: date
    dzien_kosztu: date | None
    kwota: Decimal
    okres_dra: Okres | None
    pozycja_placy_id: int | None
    ppk: bool


@dataclass(frozen=True, slots=True)
class PodgladRoznicPlac:
    miesiac: Okres
    nalezne: Decimal
    wplacono_w_terminie: Decimal
    wiersze: tuple[WierszPlac, ...]
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikRoznicPlac:
    zapisane: tuple[int, ...]
    cofniete: tuple[int, ...]
    uwagi: tuple[str, ...]

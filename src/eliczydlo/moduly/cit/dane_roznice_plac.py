"""Różnice od płac i składek CIT: podział wpłat, wiersze na dzień kosztu i wynik zapisu.

Bez reguł i SQL. Oczekiwane wiersze liczy `usluga_roznice_plac` z `place.usluga_koszt_plac`.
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
    # Miesiąc wypłaty, czyli miesiąc DRA. Jest też kluczem okresu wpłat `zus_platnika`.
    miesiac: Okres
    # Potrzebny tylko wtedy, gdy w terminie wpłacono część składek z kilku grup.
    podzial: tuple[PodzialSkladek, ...]


@dataclass(frozen=True, slots=True)
class WierszPlac:
    # Jedna część kwoty z jednym dniem zapłaty: NKUP na dzień ksiąg i, gdy koszt jest w innym miesiącu, część na dzień kosztu.
    opis: str
    dzien_ksiag: date
    # None znaczy, że kwota nie została zapłacona, więc zostaje tylko NKUP na dzień ksiąg.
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

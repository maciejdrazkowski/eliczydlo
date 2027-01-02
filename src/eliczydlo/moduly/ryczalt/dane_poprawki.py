"""Dane poprawki, zmniejszenia i nabywcy ewidencji ryczałtu: polecenia, pozycje i podglądy.

Kwoty są w złotych w `Decimal`. Do bazy idą w groszach przez `silnik.kwoty.na_grosze`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu


@dataclass(frozen=True, slots=True)
class PoprawPrzychod:
    wpis_id: int
    powod: str
    # `None` znaczy samo storno. Podana kwota tworzy poprawkę z tą samą datą, numerem i rodzajem wpisu.
    kwota: Decimal | None
    vat_nalezny: Decimal | None
    punkt: Punkt | None
    powiazany: bool | None
    zrodlo: ZrodloPrzychodu | None
    kontrahent_kraj: str | None
    kontrahent_numer: str | None


@dataclass(frozen=True, slots=True)
class PozycjaZmniejszenia:
    wpis_id: int
    kwota: Decimal
    vat_nalezny: Decimal | None
    # `None` znaczy, że reszty zmniejszenia nie trzeba przenosić na inną stawkę.
    punkt_reszty: Punkt | None


@dataclass(frozen=True, slots=True)
class ZmniejszPrzychod:
    numer_dokumentu: str
    dzien_dokumentu: date
    pozycje: tuple[PozycjaZmniejszenia, ...]
    # Faktura korygująca, z której powstało zmniejszenie. `None` znaczy zmniejszenie ręczne.
    faktura_sprzedazy_id: int | None = None


@dataclass(frozen=True, slots=True)
class UzupelnijNabywce:
    wpis_id: int
    kontrahent_kraj: str
    kontrahent_numer: str
    nr_ksef: str | None


@dataclass(frozen=True, slots=True)
class WskazanyWpis:
    id: int
    data_uzyskania: date
    numer_dowodu: str
    # Kwota przychodu wpisu w złotych, a nie kwota z dowodu.
    kwota: Decimal
    stawka: str


@dataclass(frozen=True, slots=True)
class PodgladPoprawki:
    wpis: WskazanyWpis
    nowa_kwota: Decimal | None
    nowy_punkt: Punkt | None
    nowe_zrodlo: ZrodloPrzychodu | None
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PodgladZmniejszenia:
    wpisy: tuple[WskazanyWpis, ...]
    # Zmiana w ewidencji w złotych, ujemna, bo zmniejszenie obniża przychód.
    razem: Decimal
    data_zapisu: date
    skutki: tuple[str, ...]

"""Obowiązki podatku u źródła: oświadczenie, zawiadomienie, IFT-2R, CIT-10Z, opinia o preferencjach i zwrot.

Przepisy: art. 26 ust. 2e, 3a, 3b, 3f, 7a do 7c, 7g, art. 26a ust. 1, art. 26b i art. 28b ustawy o CIT.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class Wnioskodawca(Enum):
    PODATNIK = "podatnik"
    PLATNIK = "platnik"


class ObowiazekZrodla(Enum):
    OSWIADCZENIE = "oswiadczenie"
    OSWIADCZENIE_DALSZE = "oswiadczenie_dalsze"
    ZAWIADOMIENIE_ZAKLAD = "zawiadomienie_zaklad"
    IFT2R = "ift2r"
    IFT2R_WNIOSEK = "ift2r_wniosek"
    CIT10Z = "cit10z"


@dataclass(frozen=True, slots=True)
class DaneObowiazkowZrodla:
    koniec_roku: date
    byly_wyplaty: bool
    byl_nierezydent: bool
    pobrano_podatek: bool
    # Dzień, w którym suma wypłat podmiotowi powiązanemu spoza Polski przekroczyła próg, art. 26 ust. 2e.
    dzien_przekroczenia: date | None
    oswiadczenie_zlozono: date | None
    # Wypłaty po złożeniu oświadczenia, z których płatnik może nie stosować progu do końca roku, art. 26 ust. 7f.
    dalsze_wyplaty: bool
    # Brak źródła w programie: wypłata zakładowi bez poboru i wniosek o informację nie mają jeszcze pola.
    dzien_wyplaty_zakladowi: date | None
    dzien_wniosku_informacji: date | None


@dataclass(frozen=True, slots=True)
class DaneOpinii:
    dzien_wniosku: date


@dataclass(frozen=True, slots=True)
class DaneZwrotu:
    pobrany: Decimal
    podstawa: Decimal
    stawka_nalezna: Decimal
    wnioskodawca: Wnioskodawca
    wlasne_srodki: bool
    dzien_wniosku: date


@dataclass(frozen=True, slots=True)
class PokazObowiazki:
    rok: int


@dataclass(frozen=True, slots=True)
class OdnotujObowiazek:
    obowiazek: ObowiazekZrodla
    rok: int
    zlozono: date
    identyfikator: str | None
    skladajacy: str | None
    kierownik: bool | None


@dataclass(frozen=True, slots=True)
class ZapiszOswiadczenieZrodla:
    rok: int
    zlozono: date
    identyfikator: str | None
    skladajacy: str | None
    kierownik: bool | None


@dataclass(frozen=True, slots=True)
class CofnijZlozenieZrodla:
    zlozenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class CofnietoZlozenie:
    zlozenie_id: int


@dataclass(frozen=True, slots=True)
class WniosekOpinii:
    id: int
    oplata: Decimal
    termin_oplaty: date
    termin_wydania: date

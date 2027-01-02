"""Typy sposobu: droga postępowania, którą doradca pokazuje wraz z przepisem, kwotą i stanem na dzień."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.moduly.doradca.dane_karty import PodstawaKarty
from eliczydlo.silnik.wybor import Gdy


class Werdykt(Enum):
    DZIALA = auto()
    DZIALA_WARUNKOWO = auto()
    SPORNE = auto()
    NIE_OPLACA_SIE = auto()
    NIE_DZIALA_JUZ = auto()
    NIELEGALNE = auto()
    NIEUSTALONE = auto()


class Zakladka(Enum):
    MOZNA = auto()
    UWAZAJ = auto()


class KoniecWedlug(Enum):
    KALENDARZ = auto()
    ROK_PODATKOWY_CIT = auto()


@dataclass(frozen=True, slots=True)
class Argument:
    zrodlo: str
    teza: str


@dataclass(frozen=True, slots=True)
class Orzeczenie:
    sygnatura: str
    teza: str


@dataclass(frozen=True, slots=True)
class WartoscTekstu:
    # `nazwa` to wstawka `{nazwa}` w tekście, `klucz` to fakt albo komórka tabeli, `na_dzien` None znaczy dzień pytania.
    nazwa: str
    klucz: str
    na_dzien: date | None


@dataclass(frozen=True, slots=True)
class KluczPrzykladu:
    klucz: str
    na_dzien: date | None


@dataclass(frozen=True, slots=True)
class Przyklad:
    dzien: date
    klucze: tuple[KluczPrzykladu, ...]


@dataclass(frozen=True, slots=True)
class Sposob:
    kod: str
    nazwa: str
    werdykt: Werdykt
    dotyczy: tuple[Gdy, ...]
    dotyczy_opis: str
    zdanie: str
    warunki: tuple[str, ...]
    kroki: tuple[str, ...]
    ile_daje: str
    przyklad: Przyklad | None
    co_moze_pojsc_zle: str
    co_mowia_zle: str
    na_2027: str
    dlaczego: str
    za: tuple[Argument, ...]
    przeciw: tuple[Argument, ...]
    orzeczenia: tuple[Orzeczenie, ...]
    karty: tuple[str, ...]
    podstawy: tuple[PodstawaKarty, ...]
    # Numer podstawy od 1 i ostatni dzień jej brzmienia, który wolno czytać zamiast dnia pytania.
    stan_na: tuple[tuple[int, date], ...]
    wartosci: tuple[WartoscTekstu, ...]
    sprawdzono: date
    wazna_do: date
    obowiazuje_od: date | None
    obowiazuje_do: date | None
    koniec_wedlug: KoniecWedlug
    po_koncu: str
    kroki_po_koncu: tuple[int, ...]
    wstrzymane: str


@dataclass(frozen=True, slots=True)
class Pomysl:
    sposob: Sposob
    zakladka: Zakladka
    etykieta: str
    komunikat: str

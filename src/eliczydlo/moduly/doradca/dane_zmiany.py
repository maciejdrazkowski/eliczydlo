"""Typy „Zmiany w prawie”: zmiana ustawy z terminem, lista zmian i wynik widoczny dla firmy na dany dzień."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.doradca.dane_pomysly import KartaPomyslu, PrzepisPomyslu
from eliczydlo.moduly.doradca.dane_sposoby import WartoscTekstu
from eliczydlo.silnik.odmowa import Podstawa
from eliczydlo.silnik.wybor import Gdy


@dataclass(frozen=True, slots=True)
class TerminZmiany:
    # `nazwa` to wstawka `{nazwa}` w zdaniu, a dzień bierze się z terminu, który zna przepis `klucz`.
    nazwa: str
    klucz: str
    zdarzenie: date


@dataclass(frozen=True, slots=True)
class ZmianaPrawa:
    kod: str
    od: date
    # Dla CIT zmiana zaczyna się z rokiem podatkowym, a nie z dniem `od`.
    wedlug_roku_cit: bool
    zdanie: str
    dotyczy: tuple[Gdy, ...]
    dotyczy_opis: str
    karty: tuple[str, ...]
    sposoby: tuple[str, ...]
    wartosci: tuple[WartoscTekstu, ...]
    terminy: tuple[TerminZmiany, ...]
    podstawy: tuple[Podstawa, ...]


@dataclass(frozen=True, slots=True)
class ZmianyPrawa:
    sprawdzono_do: date
    zmiany: tuple[ZmianaPrawa, ...]


@dataclass(frozen=True, slots=True)
class PokazZmianyPrawa:
    dzien: date | None


@dataclass(frozen=True, slots=True)
class WierszZmiany:
    id: int
    od: date
    od_opis: str
    zdanie: str
    przepisy: tuple[PrzepisPomyslu, ...]
    karty: tuple[KartaPomyslu, ...]
    sposoby: tuple[tuple[str, str], ...]
    przyszla: bool


@dataclass(frozen=True, slots=True)
class WynikZmian:
    wiersze: tuple[WierszZmiany, ...]
    sprawdzono_do: date
    zdanie: str
    zastrzezenie: str

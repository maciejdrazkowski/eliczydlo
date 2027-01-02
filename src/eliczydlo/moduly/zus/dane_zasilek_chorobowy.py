"""Dane zasiłku chorobowego właściciela: odpowiedzi na pytania zasiłkowe, miesiące składek i polecenie z formularza."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class PrzyczynaZasilku(Enum):
    CHOROBA = auto()
    CIAZA = auto()
    GRUZLICA = auto()
    DAWCA = auto()
    WYPADEK_W_DRODZE = auto()


@dataclass(frozen=True, slots=True)
class OdpowiedziZasilku:
    przyczyna: PrzyczynaZasilku
    # Absolwent zgłoszony w ciągu 90 dni albo wypadek w drodze: prawo od pierwszego dnia ubezpieczenia.
    bez_wyczekiwania: bool
    # Dni z innego tytułu ubezpieczenia, które przerwa do 30 dni łączy z bieżącym (ZAS art. 4 ust. 2).
    poprzednie_dni_ubezpieczenia: int
    # Dni już wykorzystane w bieżącym okresie zasiłkowym (ZAS art. 9).
    dni_wykorzystane: int
    # Składki zaległe w dniu powstania prawa. None znaczy, że kwoty nie podano.
    zadluzenie: Decimal | None
    # Podstawa z poprzedniego zasiłku, gdy przerwa była krótsza niż miesiąc. None znaczy, że nie było poprzedniego zasiłku.
    poprzednia_podstawa: Decimal | None


@dataclass(frozen=True, slots=True)
class MiesiacZasilku:
    miesiac: Okres
    # Podstawa chorobowa i najniższa podstawa przed odliczeniem od przychodu, tak jak są w składkach miesiąca.
    podstawa_chorobowa: Decimal
    najnizsza_podstawa: Decimal
    dni_niezdolnosci: int


@dataclass(frozen=True, slots=True)
class DaneZasilkuWlasciciela:
    od: date
    do: date
    chorobowe_od: date
    miesiace: tuple[MiesiacZasilku, ...]
    najnizsza_miesiaca_prawa: Decimal
    zawsze_od_pelnej: bool
    odpowiedzi: OdpowiedziZasilku


@dataclass(frozen=True, slots=True)
class PolecenieZasilku:
    osoba_id: int
    od: date
    do: date
    przyczyna: PrzyczynaZasilku
    bez_wyczekiwania: bool
    poprzednie_dni_ubezpieczenia: int
    dni_wykorzystane: int
    zadluzenie: Decimal | None
    poprzednia_podstawa: Decimal | None

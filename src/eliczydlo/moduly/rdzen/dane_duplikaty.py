"""Typy rozstrzygania duplikatów dokumentów: pary podobnych dokumentów, odpowiedź użytkownika, podgląd i listy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from eliczydlo.moduly.rdzen.dane_dokumenty import Dokument
from eliczydlo.silnik.okres import Okres


class Rozstrzygniecie(Enum):
    # Wartości są równe ograniczeniom CHECK w tabeli rozstrzygniecie_duplikatu.
    DUPLIKAT = "duplikat"
    NIE_DUPLIKAT = "nie_duplikat"


class PowodPary(Enum):
    # Kolejność jest kolejnością sprawdzania: pierwszy spełniony warunek podaje powód pary.
    NUMER_KSEF = "numer_ksef"
    NUMER_I_KONTRAHENT = "numer_i_kontrahent"
    NUMER_I_KWOTA = "numer_i_kwota"
    KONTRAHENT_KWOTA_I_DATA = "kontrahent_kwota_i_data"


def nazwa_dokumentu(dokument: Dokument) -> str:
    """Numer dokumentu, a gdy go nie ma, nazwa pliku. Tak dokument pokazuje się w kolumnach."""
    return dokument.numer_dokumentu or dokument.nazwa_pliku


@dataclass(frozen=True, slots=True)
class ParaDokumentow:
    """Para podobnych dokumentów. `a` jest starszy, `b` młodszy. `id` to numer młodszego razy 10**9 plus starszego."""

    id: int
    a: Dokument
    b: Dokument
    powod: PowodPary
    zgodne: tuple[str, ...]
    rozne: tuple[str, ...]

    @property
    def pierwszy(self) -> str:
        return nazwa_dokumentu(self.a)

    @property
    def drugi(self) -> str:
        return nazwa_dokumentu(self.b)

    @property
    def rozne_tekst(self) -> str:
        return ", ".join(self.rozne)


@dataclass(frozen=True, slots=True)
class PokazPary:
    """Okres wybiera pary z datą w okresie albo bez daty. Bez okresu są wszystkie pary."""

    okres: Okres | None


@dataclass(frozen=True, slots=True)
class ListaPar:
    wiersze: tuple[ParaDokumentow, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RozstrzygnijPare:
    dokument_a_id: int
    dokument_b_id: int
    rozstrzygniecie: Rozstrzygniecie


@dataclass(frozen=True, slots=True)
class PodgladPary:
    """Skutek odpowiedzi dla pary. `a` jest starszy, `b` młodszy. `do_stornowania` to numer wpisu młodszego, gdy oba są przypięte."""

    skutki: tuple[str, ...]
    a: Dokument
    b: Dokument
    zostaje_id: int | None
    do_stornowania: str | None

    @property
    def pierwszy(self) -> str:
        return nazwa_dokumentu(self.a)

    @property
    def drugi(self) -> str:
        return nazwa_dokumentu(self.b)


@dataclass(frozen=True, slots=True)
class WynikPary:
    id: int
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CofnijRozstrzygniecie:
    rozstrzygniecie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class WierszRozstrzygniecia:
    """Wiersz tabeli rozstrzygniecie_duplikatu bez dokumentów, czynny albo cofnięty."""

    id: int
    dokument_a_id: int
    dokument_b_id: int
    rozstrzygniecie: Rozstrzygniecie
    utworzono: datetime


@dataclass(frozen=True, slots=True)
class RozstrzygnietaPara:
    id: int
    a: Dokument
    b: Dokument
    rozstrzygniecie: Rozstrzygniecie
    kiedy: datetime

    @property
    def pierwszy(self) -> str:
        return nazwa_dokumentu(self.a)

    @property
    def drugi(self) -> str:
        return nazwa_dokumentu(self.b)


@dataclass(frozen=True, slots=True)
class PokazRozstrzygniete:
    """Bez pól: lista pokazuje wszystkie czynne odpowiedzi."""


@dataclass(frozen=True, slots=True)
class ListaRozstrzygnietych:
    wiersze: tuple[RozstrzygnietaPara, ...]
    uwagi: tuple[str, ...]

"""Dane oznaczeń OSS i IOSS na pozycjach sprzedaży: rodzaj, stawka państwa, źródło stawki i wyniki dla deklaracji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres


class RodzajOss(Enum):
    # Wartości są tekstem z kolumny `oss_rodzaj`, więc zapis i odczyt nie tłumaczą nazw.
    WSTO = "wsto"
    TBE = "tbe"
    POZA_OSS = "poza_oss"
    IOSS = "ioss"
    IOSS_AKCYZA = "ioss_akcyza"


@dataclass(frozen=True, slots=True)
class PokazPozycjeOss:
    okres: Okres
    tylko_bez_oznaczenia: bool


@dataclass(frozen=True, slots=True)
class PozycjaOss:
    # `id` to numer pozycji, a `rodzaj`, `stawka` i `zrodlo` są None, gdy pozycja nie ma oznaczenia.
    id: int
    faktura_id: int
    numer: str
    dzien: date
    nabywca: str
    kraj: str
    nazwa: str
    netto: Decimal
    waluta: str
    rodzaj: RodzajOss | None
    stawka: Decimal | None
    zrodlo: str | None


@dataclass(frozen=True, slots=True)
class ListaOss:
    wiersze: tuple[PozycjaOss, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WskazanaPozycja:
    pozycja_id: int


@dataclass(frozen=True, slots=True)
class ZmienOss:
    pozycje: tuple[WskazanaPozycja, ...]
    rodzaj: RodzajOss
    stawka: Decimal | None
    zrodlo: str | None
    powod: str
    # Kraj, z którego wysłano towar. Potrzebny tylko przy WSTO, więc dla innych rodzajów jest pusty.
    kraj_wysylki: str | None = None


@dataclass(frozen=True, slots=True)
class ZmianaOss:
    pozycja_id: int
    numer: str
    nazwa: str
    bylo: str
    bedzie: str


@dataclass(frozen=True, slots=True)
class PodgladOss:
    skutki: tuple[str, ...]
    zmiany: tuple[ZmianaOss, ...]


@dataclass(frozen=True, slots=True)
class WynikOss:
    zdanie: str
    zmieniono: int


@dataclass(frozen=True, slots=True)
class OznaczenieOss:
    # Oznaczenie czynne dla pozycji: z decyzji, a gdy jej nie ma, z kolumn pozycji. Bez oznaczenia wszystko None.
    pozycja_id: int
    rodzaj: RodzajOss | None
    stawka: Decimal | None
    zrodlo: str | None
    # Kraj wysyłki z decyzji. Kolumny pozycji go nie mają, więc bez decyzji jest None.
    kraj_wysylki: str | None


@dataclass(frozen=True, slots=True)
class WysylkaOss:
    # Sprzedaż WSTO w okresie. `kraj_wysylki` jest None, gdy kraju nie wpisano, i nie wolno go wtedy zgadywać.
    pozycja_id: int
    numer: str
    kraj_wysylki: str | None


@dataclass(frozen=True, slots=True)
class SprzedazOss:
    # Kwoty w walucie faktury, a `podatek` liczony od podstawy w grupie państwo, stawka i waluta.
    panstwo: str
    stawka: Decimal
    waluta: str
    podstawa: Decimal
    podatek: Decimal

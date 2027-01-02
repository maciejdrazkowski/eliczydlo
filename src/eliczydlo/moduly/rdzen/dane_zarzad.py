"""Dane zarządu spółki z o.o.: członkowie, mandat, dane na pismach i badanie na żądanie. Same typy, bez logiki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class KoniecMandatu(Enum):
    REZYGNACJA = "rezygnacja"
    ODWOLANIE = "odwolanie"
    SMIERC = "smierc"


@dataclass(frozen=True, slots=True)
class RokObrotowy:
    """Rok obrotowy z ksiąg. `zatwierdzono` to dzień uchwały o zatwierdzeniu bilansu tego roku."""

    od: date
    do: date
    zatwierdzono: date | None


@dataclass(frozen=True, slots=True)
class DaneMandatu:
    """Wejście reguły `mandat`. Składa je usługa z kartoteki członka i lat obrotowych."""

    powolano: date
    kadencja_lat: int | None
    lata: tuple[RokObrotowy, ...]
    umowa_do: date | None
    ostatni_rok_do: date | None
    wspolna_od: date | None
    koniec: date | None
    powod: KoniecMandatu | None


@dataclass(frozen=True, slots=True)
class CzlonekZarzadu:
    id: int
    imie: str
    nazwisko: str
    funkcja: str
    osoba_id: int | None
    powolano: date
    mandat_do: date | None
    reprezentuje: bool
    uwaga: str | None


@dataclass(frozen=True, slots=True)
class ZapiszCzlonka:
    imie: str
    nazwisko: str
    funkcja: str
    osoba_id: int | None
    powolano: date
    kadencja_lat: int | None
    umowa_do: date | None
    ostatni_rok_do: date | None
    wspolna_od: date | None


@dataclass(frozen=True, slots=True)
class ZakonczMandat:
    id: int
    dzien: date
    powod: KoniecMandatu


@dataclass(frozen=True, slots=True)
class WycofajCzlonka:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapiszDaneSpolki:
    od: date
    siedziba: str
    sad: str | None
    wklady_niewniesione: bool
    grupa_spolek: str | None


@dataclass(frozen=True, slots=True)
class DanePisma:
    """Wejście reguły `dane_na_pismach`. Składa je usługa z firmy, spółki, kapitału i zawiązania."""

    firma: str
    w_organizacji: bool
    siedziba: str
    adres: str | None
    sad: str | None
    krs: str | None
    nip: str
    kapital: Decimal | None
    wklady_niewniesione: bool
    umowa_z_wzorca: bool
    grupa_spolek: str | None


@dataclass(frozen=True, slots=True)
class DaneBadania:
    """Wejście reguły `badanie_na_zadanie`."""

    nominal_zadajacych: Decimal
    kapital: Decimal


@dataclass(frozen=True, slots=True)
class PokazZarzad:
    dzien: date


@dataclass(frozen=True, slots=True)
class ListaZarzadu:
    wiersze: tuple[CzlonekZarzadu, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PokazDanePisma:
    dzien: date


@dataclass(frozen=True, slots=True)
class SprawdzBadanie:
    nominal_zadajacych: Decimal
    dzien: date


@dataclass(frozen=True, slots=True)
class WierszCzlonka:
    """Czynny wiersz `czlonek_zarzadu` tak, jak go czyta baza."""

    id: int
    imie: str
    nazwisko: str
    funkcja: str
    osoba_id: int | None
    powolano: date
    kadencja_lat: int | None
    umowa_do: date | None
    ostatni_rok_do: date | None
    wspolna_od: date | None
    koniec: date | None
    powod_konca: KoniecMandatu | None

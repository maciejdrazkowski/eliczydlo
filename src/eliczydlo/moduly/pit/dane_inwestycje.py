"""Dane zwolnienia dochodu ze strefy (SSE) i z decyzji o wsparciu (PSI): miesiące objęte decyzją, kwoty i wynik."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class PodstawaZwolnienia(Enum):
    SSE = auto()
    PSI = auto()


class RodzajPomocy(Enum):
    INWESTYCJA = auto()
    PRACA = auto()


@dataclass(frozen=True, slots=True)
class KwotyMiesiaca:
    """Kwoty całej firmy za miesiąc z ewidencji. `podatek_zwolniony` to kwota po zdyskontowaniu według rozporządzenia o pomocy."""

    przychod: Decimal
    koszty: Decimal
    podatek_zwolniony: Decimal
    na_terenie_z_decyzji: bool
    obejscie_prawa: bool


@dataclass(frozen=True, slots=True)
class MiesiacInwestycji:
    poczatek: date
    koniec: date
    # False: miesiąc przed pytanym okresem, liczy się tylko do limitu pomocy.
    w_okresie: bool
    udzial_licznik: int
    udzial_mianownik: int
    # None: użytkownik nie wpisał miesiąca.
    kwoty: KwotyMiesiaca | None


@dataclass(frozen=True, slots=True)
class DaneZwolnieniaInwestycji:
    dzien_wszczecia: date
    dzien_wydania: date
    dzien_konca: date
    # Termin zakończenia inwestycji albo początek kosztów pracy; None przy decyzji wydanej przed 2027.
    dzien_startu_pomocy: date | None
    rodzaj_pomocy: RodzajPomocy
    dzien_utraty: date | None
    miesiace: tuple[MiesiacInwestycji, ...]
    # None: nie wpisano pomocy pozostałej na 1 stycznia.
    pomoc_na_poczatek_roku: Decimal | None


@dataclass(frozen=True, slots=True)
class DochodZwolniony:
    podstawa: PodstawaZwolnienia
    przychod: Decimal
    koszty: Decimal
    dochod: Decimal


@dataclass(frozen=True, slots=True)
class DodajInwestycje:
    podstawa: PodstawaZwolnienia
    numer: str
    dzien_wszczecia: date
    dzien_wydania: date
    dzien_konca: date
    rodzaj_pomocy: RodzajPomocy
    dzien_startu_pomocy: date | None
    max_pomoc: Decimal


@dataclass(frozen=True, slots=True)
class ZmienInwestycje:
    inwestycja_id: int
    numer: str
    dzien_wszczecia: date
    dzien_wydania: date
    dzien_konca: date
    dzien_startu_pomocy: date | None
    max_pomoc: Decimal


@dataclass(frozen=True, slots=True)
class WycofajInwestycje:
    inwestycja_id: int


@dataclass(frozen=True, slots=True)
class ZapiszKwoty:
    inwestycja_id: int
    miesiac: str
    przychod: Decimal
    koszty: Decimal
    podatek_zwolniony: Decimal
    na_terenie_z_decyzji: bool
    obejscie_prawa: bool


@dataclass(frozen=True, slots=True)
class CofnijKwoty:
    kwota_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapiszPomoc:
    inwestycja_id: int
    rok: int
    pozostalo: Decimal


@dataclass(frozen=True, slots=True)
class CofnijPomoc:
    pomoc_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazInwestycje:
    rok: int


@dataclass(frozen=True, slots=True)
class PokazZwolnienie:
    rok: int
    wspolnik_id: str | None = None


@dataclass(frozen=True, slots=True)
class WynikInwestycji:
    """Wynik zapisu: numer wpisu, którego dotyczy, i zdanie dla użytkownika."""

    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class WierszInwestycji:
    id: int
    podstawa: PodstawaZwolnienia
    numer: str
    dzien_wszczecia: date
    dzien_wydania: date
    dzien_konca: date
    # Liczba miesięcy roku z wpisanymi kwotami firmy.
    miesiace: int
    przychod: Decimal
    koszty: Decimal
    podatek_zwolniony: Decimal
    # None: nie wpisano pomocy pozostałej na 1 stycznia tego roku.
    pomoc: Decimal | None
    # Podatek po utracie zwolnienia za ten rok z terminem, np. „30 000,00 zł do 20.07.2027”; None, gdy utraty nie ma.
    utrata: str | None = None


@dataclass(frozen=True, slots=True)
class ListaInwestycji:
    # Wynik listy niesie `wiersze`, jak każdy WynikLista.
    wiersze: tuple[WierszInwestycji, ...]


@dataclass(frozen=True, slots=True)
class WierszZwolnienia:
    inwestycja_id: int
    podstawa: PodstawaZwolnienia
    # Miesiące zwolnione w roku, po przecinku, albo „brak”.
    miesiace: str
    przychod: Decimal
    koszty: Decimal
    dochod: Decimal


@dataclass(frozen=True, slots=True)
class ListaZwolnienia:
    wiersze: tuple[WierszZwolnienia, ...]

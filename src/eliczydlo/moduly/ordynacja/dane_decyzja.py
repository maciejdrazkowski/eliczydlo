"""Decyzje organu o ratach i rozłożeniu: wejście usług, wiersze bazy, wynik i lista. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.ordynacja.dane_ulgi import RodzajUlgi


class Zobowiazanie67a(Enum):
    VAT = "vat"
    ZALICZKA_PIT = "zaliczka-pit"
    DOPLATA_ZEZNANIA = "doplata-zeznania"
    ZALICZKA_CIT = "zaliczka-cit"
    CIT_ROCZNY = "cit-roczny"
    SKLADKA_ZDROWOTNA = "skladka-zdrowotna"
    ZUS_DRA = "zus-dra"
    RYCZALT = "ryczalt"
    RYCZALT_ROCZNY = "ryczalt-roczny"
    PIT4 = "pit4"
    PCC = "pcc"
    CIT_RYCZALT = "cit-ryczalt"
    CIT_BUDYNKI = "cit-budynki"
    CIT_EXIT = "cit-exit"
    # Podatek u źródła płatnika (N09-3-11), OP art. 67c § 1.
    CIT_ZRODLO = "cit-zrodlo"
    # Podatek od wypłat dla wspólników będących spółkami; raty płatnika, OP art. 67c § 1.
    CIT_WYPLATY = "cit-wyplaty"


class NosicielRat(Enum):
    DECYZJA_ORGANU = auto()
    PODATEK_LOKALNY = auto()


@dataclass(frozen=True, slots=True)
class NowaRata:
    nr: int
    termin_podany: date
    kwota: Decimal
    # Odsetki i opłata prolongacyjna wliczone w ratę, czyli wszystko poza należnością.
    w_tym_odsetki: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class Rata:
    id: int
    nosiciel: NosicielRat
    nosiciel_id: int
    nr: int
    termin_podany: date
    termin: date
    kwota: Decimal
    # `None` znaczy, że rata została przeniesiona i jej podziału nie znamy.
    w_tym_odsetki: Decimal | None


@dataclass(frozen=True, slots=True)
class ZapiszDecyzje:
    zobowiazanie: Zobowiazanie67a
    # RRRR-MM, a dla rozliczeń rocznych RRRR.
    okres: str
    # `None` znaczy firmę albo właściciela JDG.
    wspolnik_id: str | None
    rodzaj: RodzajUlgi
    wniosek: date | None
    data_decyzji: date
    doreczono: date | None
    # Suma rat z decyzji albo umowy.
    kwota: Decimal
    # Kwota z decyzji, tylko do pokazania.
    oplata_prolongacyjna: Decimal | None
    termin_pierwotny: date
    raty: tuple[NowaRata, ...]
    uwagi: str | None
    # Jedyny wspólnik spółki z o.o., który nie ma `wspolnik_id`. Dotyczy tylko składek.
    osoba_id: int | None = None


@dataclass(frozen=True, slots=True)
class WycofajDecyzje:
    decyzja_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazDecyzje:
    """Lista nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class DanePodzialuRaty:
    kwota: Decimal
    w_tym_odsetki: Decimal
    # Suma czynnych wpłat raty.
    zaplacono: Decimal


@dataclass(frozen=True, slots=True)
class UlgaWSplacie:
    wydano: date
    ostatni_termin: date


@dataclass(frozen=True, slots=True)
class RataDecyzji:
    rata: Rata
    liczba_rat: int
    zobowiazanie: Zobowiazanie67a
    okres: str
    osoba_id: int | None
    rodzaj: RodzajUlgi
    termin_pierwotny: date | None
    zaplacono: Decimal


@dataclass(frozen=True, slots=True)
class DecyzjaNaLiscie:
    id: int
    zobowiazanie: Zobowiazanie67a
    okres: str
    osoba: str | None
    rodzaj: RodzajUlgi
    data_decyzji: date
    kwota: Decimal
    zaplacono: Decimal
    nastepna_rata: date | None
    do_uzupelnienia: bool


@dataclass(frozen=True, slots=True)
class WynikDecyzji:
    wiersze: tuple[DecyzjaNaLiscie, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikZapisuDecyzji:
    # Numer decyzji, po którym operacja cofnięcia znajduje wpis.
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class DecyzjaOrganu:
    """Wiersz kartoteki decyzji tak jak czyta go baza. Kwoty w złotych."""

    id: int
    zobowiazanie: Zobowiazanie67a
    okres: str
    osoba_id: int | None
    rodzaj: RodzajUlgi
    data_decyzji: date
    kwota: Decimal
    oplata_prolongacyjna: Decimal | None
    termin_pierwotny: date | None


@dataclass(frozen=True, slots=True)
class WplataRaty:
    """Czynny zapis wpłaty na ratę tak jak czyta go baza. Kwota może być ujemna przy stornie."""

    id: int
    data: date
    kwota: Decimal

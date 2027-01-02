"""Rodzaje umów i rodzaje tytułu płacowego: typy wspólne dla kroków płac, które czytają umowę."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.okres import Okno


class RodzajUmowy(Enum):
    UMOWA_O_PRACE = auto()
    UMOWA_ZLECENIA = auto()
    POWOLANIE = auto()
    UMOWA_O_DZIELO = auto()


class Kup(Enum):
    PODSTAWOWE = auto()
    PODWYZSZONE = auto()
    PROCENT20 = auto()
    TWORCA = auto()
    BRAK = auto()


class InnyTytul(Enum):
    STUDENT_DO_26 = auto()
    ZBIEG_Z_ETATEM = auto()


class ZwolnienieFp(Enum):
    POWROT_Z_URLOPU = auto()
    BEZROBOTNY_50 = auto()
    BEZROBOTNY_DO_30 = auto()


# Pola, które wpisuje się przy dodaniu i zmianie umowy. Zmiana dotyczy tylko warunków, więc osoba i rodzaj zostają.
@dataclass(frozen=True, slots=True)
class WarunkiUmowy:
    wynagradzany: bool
    kup: Kup
    pit2: bool
    pit2_platnikow: int | None
    wniosek_31c: bool
    inny_tytul: InnyTytul | None
    inny_tytul_data: date | None
    zarzad_inny_platnik: bool | None
    wymiar_licznik: int | None
    wymiar_mianownik: int | None
    norma_dobowa: Decimal | None
    dzielo_na_rzecz_pracodawcy: bool | None
    zwolnienie_fp: ZwolnienieFp | None
    zwolnienie_fp_data: date | None
    naleznosc_umowy: Decimal | None
    naleznosc_nieokreslona: bool
    dzialalnosc_oswiadczenie_data: date | None
    skladki: tuple[Skladka, ...]


@dataclass(frozen=True, slots=True)
class DodajUmowe(WarunkiUmowy):
    osoba_id: int
    rodzaj: RodzajUmowy
    # Kontrakt menedżerski nie ma kolumny w bazie, bo program nie liczy z niego wypłat: to tylko odmowa.
    kontrakt_menedzerski: bool
    od: date
    do: date | None


@dataclass(frozen=True, slots=True)
class ZmienUmowe(WarunkiUmowy):
    umowa_id: int
    zmiana_od: date


@dataclass(frozen=True, slots=True)
class UmowaPlacowa:
    id: int
    osoba_id: int
    rodzaj: RodzajUmowy
    # Cała umowa: od pierwszego dnia pierwszego okna do końca ostatniego.
    okno: Okno
    # Okno, z którego pochodzą pola warunków.
    warunki: Okno
    wynagradzany: bool
    kup: Kup
    pit2: bool
    pit2_platnikow: int | None
    wniosek_31c: bool
    inny_tytul: InnyTytul | None
    inny_tytul_data: date | None
    zarzad_inny_platnik: bool | None
    wymiar_licznik: int | None
    wymiar_mianownik: int | None
    norma_dobowa: Decimal | None
    dzielo_na_rzecz_pracodawcy: bool | None
    zwolnienie_fp: ZwolnienieFp | None
    zwolnienie_fp_data: date | None
    naleznosc_umowy: Decimal | None
    naleznosc_nieokreslona: bool
    dzialalnosc_oswiadczenie_data: date | None
    skladki: tuple[Skladka, ...]


@dataclass(frozen=True, slots=True)
class ZapisanaUmowa:
    umowa_id: int
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZgloszeniMiesiaca:
    ubezpieczeni: int
    wypadkowe: int


@dataclass(frozen=True, slots=True)
class OknoEtatu:
    osoba_id: int
    okno: Okno
    licznik: int
    mianownik: int


@dataclass(frozen=True, slots=True)
class PokazUmowy:
    rok: int
    miesiac: int


@dataclass(frozen=True, slots=True)
class WierszUmowy:
    id: int
    osoba: str
    rodzaj: RodzajUmowy
    od: date
    do: date | None
    wymiar: str
    tytul: str


@dataclass(frozen=True, slots=True)
class ListaUmow:
    wiersze: tuple[WierszUmowy, ...]

"""Tytuł podlegania: rodzaj tytułu, dane wejściowe reguł i wynik dla miesiąca oraz polecenie renty."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, StrEnum

from eliczydlo.moduly.zus.dane_kartoteka import RodzajUlgi
from eliczydlo.silnik.okres import Okno, Okres


class RodzajTytulu(Enum):
    DZIALALNOSC = "dzialalnosc"
    WSPOLNIK_JEDNOOSOBOWEJ_ZOO = "wspolnik_jednoosobowej_zoo"
    WSPOLNIK_SPOLKI_OSOBOWEJ = "wspolnik_spolki_osobowej"
    OSOBA_WSPOLPRACUJACA = "osoba_wspolpracujaca"


class Swiadczenie(Enum):
    BRAK = "brak"
    RENTA_NIEZDOLNOSC = "renta_niezdolnosc"
    INNA_RENTA = "inna_renta"
    EMERYTURA = "emerytura"


class RodzajRenty(StrEnum):
    # Wartości to zapis oświadczenia `zus.rodzaj_renty`, bo tak je czyta odczyt.
    NIEZDOLNOSC = "niezdolnosc"
    INNA = "inna"


@dataclass(frozen=True, slots=True)
class DaneOkresuTytulu:
    rodzaj: RodzajTytulu
    miesiac: Okres
    # Okno tytułu: początek i koniec wiersza, koniec `None` znaczy, że trwa.
    poczatek: date
    koniec: date | None
    zawieszenia: tuple[Okno, ...]


@dataclass(frozen=True, slots=True)
class DaneZbiegu:
    rodzaj: RodzajTytulu
    tytul_od: date
    wybrany_tytul: bool
    swiadczenie: Swiadczenie
    macierzynski: bool
    podstawa_etatu: Decimal | None
    podstawa_zlecenia: Decimal | None
    zlecenie_od: date | None
    wybor_zlecenia: bool
    podstawa_ulgowa: bool
    wniosek_er: bool
    wniosek_chorobowe: bool


@dataclass(frozen=True, slots=True)
class OknoPodlegania:
    okres: Okres
    okres_ubezpieczenia_id: int | None
    okres_wspolnika_id: int | None
    kod_tytulu: str | None
    rodzaj: RodzajTytulu
    er_obowiazkowe: bool
    er_dobrowolne: bool
    chorobowe: bool
    wypadkowe: bool
    ulga: RodzajUlgi | None
    zawieszone: bool


@dataclass(frozen=True, slots=True)
class ZapiszRodzajRenty:
    osoba_id: int
    od: date
    do: date
    rodzaj: RodzajRenty

"""Dane polityki rachunkowości: rodzaje wartości, wiersz polityki, polecenia i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okno, Okres


class ZalacznikSprawozdania(Enum):
    ZAL_1 = auto()
    ZAL_4 = auto()
    ZAL_5 = auto()


class WariantRzis(Enum):
    POROWNAWCZY = auto()
    KALKULACYJNY = auto()


class MetodaZapasow(Enum):
    ILOSCIOWO_WARTOSCIOWA = auto()
    ILOSCIOWA = auto()
    WARTOSCIOWA = auto()
    ODPIS_W_KOSZTY = auto()


class KategoriaJednostki(Enum):
    MIKRO = auto()
    MALA = auto()
    SREDNIA = auto()
    DUZA = auto()
    POZOSTALA = auto()


@dataclass(frozen=True, slots=True)
class Polityka:
    """Wersja polityki z tabeli. `None` to wartość, której nie wpisano, np. w przeniesionym wierszu."""

    id: int
    okno: Okno
    uchwala_data: date
    uchwala_oznaczenie: str
    zalacznik_sprawozdania: ZalacznikSprawozdania
    wariant_rzis: WariantRzis
    odroczony_podatek: bool
    amortyzacja_podatkowa: bool
    prog_rmk: Decimal
    leasing_podatkowy: bool
    rachunek_przeplywow: bool
    bez_sprawozdania_z_dzialalnosci: bool
    konto_emerytalne: str | None
    metoda_wyceny: str | None
    metoda_zapasow: MetodaZapasow | None
    rezygnacja_z_ostroznosci: bool
    eksploatacja_od: date | None
    ochrona_danych: str | None


@dataclass(frozen=True, slots=True)
class UstalPolityke:
    od: date
    uchwala_data: date
    uchwala_oznaczenie: str
    zalacznik_sprawozdania: ZalacznikSprawozdania
    wariant_rzis: WariantRzis
    odroczony_podatek: bool
    amortyzacja_podatkowa: bool
    prog_rmk: Decimal
    leasing_podatkowy: bool
    rachunek_przeplywow: bool
    bez_sprawozdania_z_dzialalnosci: bool
    konto_emerytalne: str | None
    metoda_wyceny: str
    metoda_zapasow: MetodaZapasow | None
    rezygnacja_z_ostroznosci: bool
    eksploatacja_od: date
    ochrona_danych: str


@dataclass(frozen=True, slots=True)
class PokazPolityke:
    dzien: date


@dataclass(frozen=True, slots=True)
class DokumentacjaPolityki:
    dzien: date


@dataclass(frozen=True, slots=True)
class UstawOsobe:
    osoba: str
    od: date


@dataclass(frozen=True, slots=True)
class PodgladPolityki:
    skutki: tuple[str, ...]
    od: date
    zmienione: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class KartaPolityki:
    """Polityka obowiązująca w dniu z osobą odpowiedzialną za zapisy, bo karta pokazuje obie."""

    polityka: Polityka
    osoba: str | None


@dataclass(frozen=True, slots=True)
class DaneZmianyPolityki:
    od: date
    rok: Okres
    uchwala_data: date


@dataclass(frozen=True, slots=True)
class DaneOstroznosci:
    rezygnuje: bool
    kategoria: KategoriaJednostki | None

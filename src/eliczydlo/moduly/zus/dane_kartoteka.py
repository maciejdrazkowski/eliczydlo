"""Dane kartoteki składek właściciela: typy poleceń, odczytów i wyniku zapisu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, StrEnum

from eliczydlo.silnik.okres import Okres


class RodzajUlgi(StrEnum):
    ULGA_NA_START = "ulga_na_start"
    PREFERENCYJNE = "preferencyjne_skladki"
    MZP = "maly_zus_plus"


class RodzajWspolnika(StrEnum):
    JEDNOOSOBOWA_ZOO = "jednoosobowa_zoo"
    SPOLKA_OSOBOWA = "spolka_osobowa"


class TytulSkladek(StrEnum):
    JDG = "jdg"
    WSPOLNIK = "wspolnik"


class Skladka(StrEnum):
    EMERYTALNE = "emerytalne"
    RENTOWE = "rentowe"
    WYPADKOWE = "wypadkowe"
    CHOROBOWE = "chorobowe"
    ZDROWOTNE = "zdrowotne"


class PodstawaZdrowotnej(StrEnum):
    DOCHOD = "dochod"
    PRZYCHOD = "przychod"
    RYCZALT = "ryczalt"


class RodzajSkladki(Enum):
    SPOLECZNE = "spoleczne"
    FP_FS = "fp_fs"
    ZDROWOTNA = "zdrowotna"


class ZmianaPodstawy(Enum):
    # BEZ_ZMIAN zostawia zapisaną kwotę, a przy nowym wierszu znaczy najniższą.
    BEZ_ZMIAN = "bez_zmian"
    NAJNIZSZA = "najnizsza"
    KWOTA = "kwota"


@dataclass(frozen=True, slots=True)
class ZapiszOkres:
    id: int | None
    osoba_id: int
    kod_tytulu: str
    od: date
    do: date | None
    zgloszono: date | None
    zakres: tuple[Skladka, ...]
    podstawa_zdrowotnej: PodstawaZdrowotnej
    zmiana_podstawy: ZmianaPodstawy
    podstawa_deklarowana: Decimal | None
    rezygnacja_z_ulgi: bool
    wspolpracuje_z: int | None


@dataclass(frozen=True, slots=True)
class ZakonczOkres:
    okres_id: int
    do: date


@dataclass(frozen=True, slots=True)
class ZapiszOkresWspolnika:
    id: int | None
    osoba_id: int
    rodzaj: RodzajWspolnika
    kod_tytulu: str | None
    od: date
    do: date | None
    trwa: bool
    zgloszono: date | None
    chorobowa: bool | None
    wniosek_er: bool | None
    zmiana_podstawy: ZmianaPodstawy
    podstawa_deklarowana: Decimal | None


@dataclass(frozen=True, slots=True)
class ZmienChorobowa:
    okres_wspolnika_id: int
    od: date
    chorobowa: bool


@dataclass(frozen=True, slots=True)
class WybierzTytul:
    okres_wspolnika_id: int
    od: date
    tytul: TytulSkladek


@dataclass(frozen=True, slots=True)
class OkresOsoby:
    id: int
    osoba_id: int
    kod_tytulu: str
    od: date
    do: date | None
    zgloszono: date | None
    zakres: tuple[Skladka, ...]
    podstawa_deklarowana: Decimal | None
    wspolpracuje_z_osoba_id: int | None


@dataclass(frozen=True, slots=True)
class OkresWspolnika:
    id: int
    osoba_id: int
    rodzaj: RodzajWspolnika
    kod_tytulu: str | None
    od: date
    do: date | None
    zgloszono: date | None
    chorobowa: bool | None
    wniosek_er: bool | None
    podstawa_deklarowana: Decimal | None


@dataclass(frozen=True, slots=True)
class SkutekZapisu:
    id: int | None
    przed: str
    po: str
    do_korekty: tuple[Okres, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikZapisu:
    id: int
    do_korekty: tuple[Okres, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PodstawaEtatu:
    id: int
    osoba_id: int
    od: date
    do: date | None
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszPodstaweEtatu:
    # `id = None` to nowy wpis, liczba to poprawka tego wpisu. Miesiące, nie dni: `do` to koniec `miesiac_do`.
    id: int | None
    osoba_id: int
    miesiac_od: Okres
    miesiac_do: Okres | None
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapiszZlecenieObce:
    osoba_id: int
    od: date
    do: date
    podstawa: Decimal
    wybrany_tytul: bool


@dataclass(frozen=True, slots=True)
class ZmienPodstaweZlecenia:
    osoba_id: int
    umowa_od: date
    od_miesiaca: Okres
    podstawa: Decimal


@dataclass(frozen=True, slots=True)
class ZlecenieObce:
    od: date
    do: date
    podstawa: Decimal
    wybrany_tytul: bool

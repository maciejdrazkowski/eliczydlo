"""Dane osób, wspólników i ich adresów: kształty wejść, wyników i wierszy kartoteki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from eliczydlo.silnik.firma import Opodatkowanie


class Rola(Enum):
    # Wartości to nazwy z kolumny `osoba.rola`, bez nich baza nie przyjmie zapisu.
    WLASCICIEL = "wlasciciel"
    OSOBA_WSPOLPRACUJACA = "osoba_wspolpracujaca"
    PRACOWNIK = "pracownik"
    WSPOLNIK = "wspolnik"


@dataclass(frozen=True, slots=True)
class Adres:
    wojewodztwo: str | None
    powiat: str | None
    gmina: str | None
    miejscowosc: str | None
    ulica: str | None
    nr_domu: str | None
    nr_lokalu: str | None
    kod_pocztowy: str | None


@dataclass(frozen=True, slots=True)
class AdresZagraniczny:
    """Adres w kraju z `kraj_zamieszkania`."""

    miejscowosc: str | None
    kod: str | None
    ulica: str | None
    numer: str | None


@dataclass(frozen=True, slots=True)
class DaneOsoby:
    id: int
    imie: str
    nazwisko: str
    pesel: str | None
    nip: str | None
    rola: Rola
    # NULL = nie podano. Osoba z PESEL ma je z numeru, a osoba ze starej bazy bez PESEL nie ma ich wcale.
    data_urodzenia: date | None
    kobieta: bool | None
    adres: Adres
    kod_urzedu_skarbowego: str | None
    wycofana: bool
    kraj_zamieszkania: str | None
    adres_zagraniczny: AdresZagraniczny | None
    nr_zagraniczny: str | None
    kraj_wydania_numeru: str | None


@dataclass(frozen=True, slots=True)
class ZapiszOsobe:
    """`id` None oznacza nową osobę."""

    id: int | None
    imie: str
    nazwisko: str
    pesel: str | None
    data_urodzenia: date | None
    kobieta: bool | None
    nip: str | None
    rola: Rola
    adres: Adres
    kod_urzedu_skarbowego: str | None
    kraj_zamieszkania: str | None = None
    adres_zagraniczny: AdresZagraniczny | None = None
    nr_zagraniczny: str | None = None
    kraj_wydania_numeru: str | None = None
    # Pusta wartość przy zmianie nie kasuje zapisanej. Kasuje ją tylko ta flaga, jak `usun_pkd_pozostale` w firmie.
    usun_nieobowiazkowe: bool = False


@dataclass(frozen=True, slots=True)
class AdresZus:
    kod: str | None
    miejscowosc: str | None
    gmina: str | None
    ulica: str | None
    dom: str | None
    lokal: str | None
    telefon: str | None


@dataclass(frozen=True, slots=True)
class UzupelnijOsobe:
    """Pole `None` zostawia kolumnę bez zmian."""

    osoba_id: int
    kod_zawodu: str | None
    kod_oddzialu_nfz: str | None
    obywatelstwo: str | None
    zameldowanie: AdresZus | None
    korespondencja: AdresZus | None
    nazwisko_rodowe: str | None = None


@dataclass(frozen=True, slots=True)
class DaneZusOsoby:
    nazwisko_rodowe: str | None
    obywatelstwo: str | None
    kod_zawodu: str | None
    kod_oddzialu_nfz: str | None
    zameldowanie: AdresZus | None
    korespondencja: AdresZus | None


@dataclass(frozen=True, slots=True)
class Podatnik:
    imie: str
    nazwisko: str
    data_urodzenia: date
    nip: str | None
    pesel: str | None


@dataclass(frozen=True, slots=True)
class UdzialWspolnika:
    osoba_id: int
    licznik: int
    mianownik: int
    forma: Opodatkowanie


@dataclass(frozen=True, slots=True)
class UstawWspolnikow:
    od: date
    wspolnicy: tuple[UdzialWspolnika, ...]


@dataclass(frozen=True, slots=True)
class WierszWspolnika:
    id: str
    osoba_id: int | None
    nazwa: str
    licznik: int
    mianownik: int
    forma: Opodatkowanie
    od: date
    do: date | None


@dataclass(frozen=True, slots=True)
class PokazOsoby:
    rola: Rola | None


@dataclass(frozen=True, slots=True)
class ListaOsob:
    wiersze: tuple[DaneOsoby, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WycofajOsobe:
    osoba_id: int


@dataclass(frozen=True, slots=True)
class PrzywrocOsobe:
    osoba_id: int


@dataclass(frozen=True, slots=True)
class PokazWspolnikow:
    dzien: date


@dataclass(frozen=True, slots=True)
class ListaWspolnikow:
    wiersze: tuple[WierszWspolnika, ...]
    uwagi: tuple[str, ...]

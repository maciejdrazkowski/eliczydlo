"""Dane zdarzeń podmiotu, złożeń i deklaracji: kształt poleceń, odczytów i tabele reguł.

Wartości w polach `Decimal` są w złotych z groszami. Baza trzyma je w groszach, a zamienia je `baza_zlozenia`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class RodzajZdarzenia(Enum):
    WPIS_KRS = "wpis_krs"
    ZBYCIE_UDZIALOW = "zbycie_udzialow"
    ZMIANA_KRS = "zmiana_krs"
    UMOWA_SPOLKI = "umowa_spolki"
    UCHWALA_ZATWIERDZENIA = "uchwala_zatwierdzenia"
    WYKRESLENIE = "wykreslenie"
    OTWARCIE_LIKWIDACJI = "otwarcie_likwidacji"
    OGLOSZENIE_LIKWIDACJI = "ogloszenie_likwidacji"
    ZATWIERDZENIE_LIKWIDACJI = "zatwierdzenie_likwidacji"
    OGLOSZENIE_UPADLOSCI = "ogloszenie_upadlosci"
    PRZEKSZTALCENIE = "przeksztalcenie"


class FormaUmowy(Enum):
    S24 = "s24"
    NOTARIALNA = "notarialna"


@dataclass(frozen=True, slots=True)
class NoweZdarzenie:
    rodzaj: RodzajZdarzenia
    data: date
    forma: FormaUmowy | None = None
    kapital: Decimal | None = None
    udzial: Decimal | None = None
    oplaty: Decimal | None = None
    bilans: date | None = None
    # Tylko przekształcenie JDG niesie NIP spółki. NULL znaczy, że spółki nie ma w programie.
    nip_spolki: str | None = None


@dataclass(frozen=True, slots=True)
class Zdarzenie:
    id: int
    rodzaj: RodzajZdarzenia
    data: date
    forma: FormaUmowy | None
    kapital: Decimal | None
    udzial: Decimal | None
    oplaty: Decimal | None
    bilans: date | None
    nip_spolki: str | None = None


@dataclass(frozen=True, slots=True)
class PokazZdarzenia:
    """Bez pól: lista pokazuje wszystkie czynne zdarzenia firmy."""


@dataclass(frozen=True, slots=True)
class WierszZdarzenia:
    id: int
    rodzaj: RodzajZdarzenia
    nazwa: str
    data: date
    wolno_wycofac: bool
    # Pusty tekst znaczy, że wycofanie jest dostępne.
    powod_blokady: str


@dataclass(frozen=True, slots=True)
class ListaZdarzen:
    wiersze: tuple[WierszZdarzenia, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CofnijZdarzenie:
    zdarzenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PodgladCofnieciaZdarzenia:
    skutki: tuple[str, ...]
    nazwa: str
    data: date


class KanalZlozenia(Enum):
    # Gmina, sąd upadłościowy i urząd marszałkowski też są urzędem, bo pismo idzie do urzędu.
    URZAD = "urzad"
    ZUS = "zus"
    CEIDG = "ceidg"
    KRS = "krs"
    CRBR = "crbr"
    GUS = "gus"


class StatusZlozenia(Enum):
    WYSLANE = "wyslane"
    PRZYJETE = "przyjete"
    ODRZUCONE = "odrzucone"


class ZrodloZlozenia(Enum):
    PROGRAM = "program"
    RECZNIE = "recznie"


@dataclass(frozen=True, slots=True)
class NoweZlozenie:
    kanal: KanalZlozenia
    rodzaj: str
    okres: str | None
    zlozono: datetime
    status: StatusZlozenia
    zrodlo: ZrodloZlozenia
    identyfikator: str | None = None
    numer_dokumentu: int | None = None
    kwota: Decimal | None = None
    deklaracja_id: int | None = None
    osoba_id: int | None = None
    uwagi: str | None = None


@dataclass(frozen=True, slots=True)
class Zlozenie:
    id: int
    kanal: KanalZlozenia
    rodzaj: str
    okres: str | None
    zlozono: datetime
    status: StatusZlozenia
    zrodlo: ZrodloZlozenia
    identyfikator: str | None
    numer_dokumentu: int | None
    kwota: Decimal | None
    deklaracja_id: int | None
    osoba_id: int | None
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class OdnotujZlozenie:
    kanal: KanalZlozenia
    rodzaj: str
    okres: str | None
    dzien: date
    status: StatusZlozenia
    identyfikator: str | None
    wspolnik_id: str | None
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class ZmienStatusZlozenia:
    zlozenie_id: int
    status: StatusZlozenia


@dataclass(frozen=True, slots=True)
class CofnijZlozenie:
    zlozenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazZlozenia:
    rok: int


@dataclass(frozen=True, slots=True)
class ListaZlozen:
    wiersze: tuple[Zlozenie, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WynikZlozenia:
    id: int
    rodzaj: str


@dataclass(frozen=True, slots=True)
class WydanieDeklaracji:
    rodzaj: str
    okres: Okres
    osoba_id: int | None
    schemat: str
    nazwa_pliku: str
    tresc: bytes
    obliczenie: Obliczenie | None
    koryguje_id: int | None
    powod_korekty: str | None
    obliczenie_id: int | None = None


@dataclass(frozen=True, slots=True)
class Deklaracja:
    id: int
    rodzaj: str
    okres: Okres
    osoba_id: int | None
    numer_korekty: int
    koryguje_id: int | None
    powod_korekty: str | None
    schemat: str | None
    obliczenie_id: int | None
    plik_id: int | None
    zatwierdzono: datetime | None
    # Dzień złożenia, gdy jest czynne złożenie albo przyjęta wysyłka; inaczej brak.
    zlozono: date | None


NAZWY_ZDARZEN: dict[RodzajZdarzenia, str] = {
    RodzajZdarzenia.WPIS_KRS: "Wpis do KRS",
    RodzajZdarzenia.ZBYCIE_UDZIALOW: "Zbycie udziałów",
    RodzajZdarzenia.ZMIANA_KRS: "Zmiana w KRS",
    RodzajZdarzenia.UMOWA_SPOLKI: "Umowa spółki",
    RodzajZdarzenia.UCHWALA_ZATWIERDZENIA: "Uchwała o zatwierdzeniu",
    RodzajZdarzenia.WYKRESLENIE: "Koniec działalności",
    RodzajZdarzenia.OTWARCIE_LIKWIDACJI: "Otwarcie likwidacji",
    RodzajZdarzenia.OGLOSZENIE_LIKWIDACJI: "Ogłoszenie likwidacji",
    RodzajZdarzenia.ZATWIERDZENIE_LIKWIDACJI: "Zatwierdzenie likwidacji",
    RodzajZdarzenia.OGLOSZENIE_UPADLOSCI: "Ogłoszenie upadłości",
    RodzajZdarzenia.PRZEKSZTALCENIE: "Przekształcenie",
}

# Co blokuje cofnięcie zdarzenia: czynne zdarzenia tych rodzajów, które są późniejsze niż cofane.
# Wpis do KRS zależy od każdego późniejszego zdarzenia, więc jego lista to wszystkie inne rodzaje.
ZALEZNE: dict[RodzajZdarzenia, tuple[RodzajZdarzenia, ...]] = {
    RodzajZdarzenia.UMOWA_SPOLKI: (RodzajZdarzenia.WPIS_KRS,),
    RodzajZdarzenia.WPIS_KRS: tuple(r for r in RodzajZdarzenia if r is not RodzajZdarzenia.WPIS_KRS),
    RodzajZdarzenia.OTWARCIE_LIKWIDACJI: (
        RodzajZdarzenia.OGLOSZENIE_LIKWIDACJI,
        RodzajZdarzenia.ZATWIERDZENIE_LIKWIDACJI,
        RodzajZdarzenia.WYKRESLENIE,
    ),
    RodzajZdarzenia.OGLOSZENIE_LIKWIDACJI: (
        RodzajZdarzenia.ZATWIERDZENIE_LIKWIDACJI,
        RodzajZdarzenia.WYKRESLENIE,
    ),
    RodzajZdarzenia.ZATWIERDZENIE_LIKWIDACJI: (RodzajZdarzenia.WYKRESLENIE,),
}

# Zdarzenie zapisane razem z innym zapisem cofa tylko ten zapis. Tekst mówi, co zrobić zamiast tego.
# Zmiana KRS dotyczy tego dopiero wtedy, gdy zmieniła kapitał.
COFA_WLASCICIEL: dict[RodzajZdarzenia, str] = {
    RodzajZdarzenia.WYKRESLENIE: "Cofnij koniec działalności.",
    RodzajZdarzenia.PRZEKSZTALCENIE: "Cofnij przekształcenie.",
    RodzajZdarzenia.ZBYCIE_UDZIALOW: "Cofnij zbycie w księdze udziałów.",
    RodzajZdarzenia.ZMIANA_KRS: "Cofnij zmianę kapitału.",
    RodzajZdarzenia.UCHWALA_ZATWIERDZENIA: "Cofnij zatwierdzenie w księgach.",
    RodzajZdarzenia.OTWARCIE_LIKWIDACJI: "Cofnij likwidację albo jej datę operacją likwidacji.",
    RodzajZdarzenia.OGLOSZENIE_LIKWIDACJI: "Cofnij likwidację albo jej datę operacją likwidacji.",
    RodzajZdarzenia.ZATWIERDZENIE_LIKWIDACJI: "Cofnij likwidację albo jej datę operacją likwidacji.",
}

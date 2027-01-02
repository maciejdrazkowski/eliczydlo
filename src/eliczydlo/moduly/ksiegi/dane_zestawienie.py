"""Dane zestawień ksiąg: dziennik, karta konta, zestawienie obrotów i sald, salda pomocnicze i uzgodnienie.

Kwoty są w `Decimal` w złotych. Saldo to Wn minus Ma, więc dodatnie znaczy stronę Wn.
Klasy `Pokaz...` są poleceniami odczytu, a pozostałe to wiersze i wyniki usługi zestawień.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.ksiegi.dane_dekret import KursDekretu, PozycjaDekretu, RodzajDowodu, ZrodloDekretu
from eliczydlo.moduly.ksiegi.dane_konto import KontoPlanu
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajZapisu
from eliczydlo.silnik.okres import Okres


class FiltrDziennika(Enum):
    WSZYSTKIE = auto()
    # Zapisy dekretów, które mają storno. Sumy i liczniki zostają za cały okres.
    STORNOWANE = auto()
    BEZ_DOWODU = auto()


class KsiegaPomocnicza(Enum):
    SRODKI_TRWALE = auto()
    KONTRAHENCI = auto()
    PRACOWNICY = auto()
    SPRZEDAZ = auto()
    ZAKUP = auto()
    KOSZTY = auto()
    KASA = auto()
    INNE = auto()


@dataclass(frozen=True, slots=True)
class PokazDziennik:
    """Miesiąc albo cały rok. Filtr zmienia tylko listę wierszy."""

    okres: Okres
    filtr: FiltrDziennika = FiltrDziennika.WSZYSTKIE


@dataclass(frozen=True, slots=True)
class PowiazanieStorna:
    numer: int
    dzien: date


@dataclass(frozen=True, slots=True)
class WierszDziennika:
    id: int
    dekret_id: int
    numer: int
    data_ujecia: date
    data_operacji: date
    data_zaksiegowania: date
    rodzaj_dowodu: RodzajDowodu | None
    numer_dowodu: str | None
    data_dowodu: date | None
    opis: str
    osoba: str | None
    konto: str
    wn: Decimal
    ma: Decimal
    wn_narastajaco: Decimal
    ma_narastajaco: Decimal
    bilans_otwarcia: bool
    wystornowany_przez: PowiazanieStorna | None
    storno_do: PowiazanieStorna | None


@dataclass(frozen=True, slots=True)
class Dziennik:
    okres: Okres
    otwarcie: tuple[WierszDziennika, ...]
    wiersze: tuple[WierszDziennika, ...]
    obroty_wn: Decimal
    obroty_ma: Decimal
    narastajaco_wn: Decimal
    narastajaco_ma: Decimal
    ile_stornowanych: int
    ile_bez_dowodu: int
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PokazKarteKonta:
    konto: str
    okres: Okres


@dataclass(frozen=True, slots=True)
class WierszKonta:
    id: int
    dekret_id: int
    numer: int
    data_ujecia: date
    opis: str
    wn: Decimal
    ma: Decimal
    saldo: Decimal


@dataclass(frozen=True, slots=True)
class KartaKonta:
    konto: str
    nazwa: str
    saldo_poczatkowe: Decimal
    wiersze: tuple[WierszKonta, ...]
    saldo_koncowe: Decimal
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WierszZestawienia:
    konto: str
    nazwa: str
    bo_wn: Decimal
    bo_ma: Decimal
    obroty_wn: Decimal
    obroty_ma: Decimal
    narastajaco_wn: Decimal
    narastajaco_ma: Decimal
    saldo_wn: Decimal
    saldo_ma: Decimal


@dataclass(frozen=True, slots=True)
class Zestawienie:
    okres: Okres
    wiersze: tuple[WierszZestawienia, ...]
    # Sumy kolumn: konto jest pusty napis, a nazwa „Razem”.
    razem: WierszZestawienia
    # Prawda, gdy poprzedni rok nie jest zamknięty, więc jego wynik jest w saldzie otwarcia konta 860.
    bo_wstepny: bool


@dataclass(frozen=True, slots=True)
class PokazZestawienie:
    okres: Okres
    bez_zamkniecia: bool = False


@dataclass(frozen=True, slots=True)
class SaldoKonta:
    konto: str
    nazwa: str
    saldo_wn: Decimal
    saldo_ma: Decimal


@dataclass(frozen=True, slots=True)
class KontoZSaldem:
    konto: KontoPlanu
    obroty_wn: Decimal
    obroty_ma: Decimal
    saldo_wn: Decimal
    saldo_ma: Decimal


@dataclass(frozen=True, slots=True)
class SaldaKsiegi:
    ksiega: KsiegaPomocnicza
    syntetyka: str
    salda: tuple[SaldoKonta, ...]
    suma_wn: Decimal
    suma_ma: Decimal


@dataclass(frozen=True, slots=True)
class PokazSaldaPomocnicze:
    dzien: date


@dataclass(frozen=True, slots=True)
class ListaSaldKsiegi:
    wiersze: tuple[SaldaKsiegi, ...]


@dataclass(frozen=True, slots=True)
class DekretOkresu:
    id: int
    numer: int
    zrodlo: ZrodloDekretu
    rodzaj_zapisu: RodzajZapisu
    koryguje_id: int | None
    data_operacji: date
    data_ujecia: date
    data_zaksiegowania: date
    rodzaj_dowodu: RodzajDowodu | None
    numer_dowodu: str | None
    data_dowodu: date | None
    opis: str
    osoba_odpowiedzialna: str | None
    dokument_id: int | None
    kurs: KursDekretu | None
    pozycje: tuple[PozycjaDekretu, ...]


@dataclass(frozen=True, slots=True)
class DaneUzgodnienia:
    dziennik_wn: Decimal
    dziennik_ma: Decimal
    zestawienie_wn: Decimal
    zestawienie_ma: Decimal
    bo_wn: Decimal
    bo_ma: Decimal
    saldo_wn: Decimal
    saldo_ma: Decimal
    dekretow: int
    luki_przeniesione: int
    najwyzszy_numer: int
    roboczych: int


@dataclass(frozen=True, slots=True)
class PokazUzgodnienie:
    okres: Okres

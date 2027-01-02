"""Dane dokumentacji cen transferowych: transakcje z rejestru, odpowiedzi o grupie, wielkości, analizie i żądaniu oraz polecenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.cit.dane import Temat


class RodzajTransakcji(Enum):
    # Wartości są zapisane w kolumnie `rodzaj`, więc zmiana nazwy członka nie zmienia danych w bazie.
    TOWAROWA = "towarowa"
    FINANSOWA = "finansowa"
    USLUGOWA = "uslugowa"
    INNA = "inna"


class StronaTransakcji(Enum):
    # Wartości są zapisane w kolumnie `strona`, a progi liczy się osobno dla kosztów i przychodów.
    KOSZTOWA = "kosztowa"
    PRZYCHODOWA = "przychodowa"


@dataclass(frozen=True, slots=True)
class TransakcjaTp:
    id: int
    # Nazwa transakcji jednorodnej. Dokumenty o tej samej nazwie sumuje się przed progiem (art. 11k ust. 4).
    nazwa: str
    rodzaj: RodzajTransakcji
    strona: StronaTransakcji
    # Wartość bez VAT w złotych, już po przeliczeniu kursem NBP.
    wartosc: Decimal
    powiazany: bool
    # None to kraj nieustalony, a reguła odmawia, zanim policzy próg.
    raj: bool | None
    zwolnienie: bool


@dataclass(frozen=True, slots=True)
class DaneDokumentacjiTp:
    koniec_roku: date
    transakcje: tuple[TransakcjaTp, ...]
    # None to wielkość nieustalona. Potrzebna tylko, gdy obowiązek lokalnej dokumentacji zachodzi.
    mikro_lub_maly: bool | None
    konsolidacja: bool
    skonsolidowane_sprawozdanie: bool
    przychody_grupy: Decimal | None
    dzien_ostatniej_analizy: date | None
    dzien_zadania: date | None


@dataclass(frozen=True, slots=True)
class OdpowiedziDokumentacjiTp:
    # Kształt odpowiedzi zapisywanych przez `odpowiedzi` z pól dataklasy. Pola `X | None` mogą zostać bez odpowiedzi.
    mikro_lub_maly: bool | None
    konsolidacja: bool
    skonsolidowane_sprawozdanie: bool
    przychody_grupy: Decimal | None
    dzien_ostatniej_analizy: date | None


@dataclass(frozen=True, slots=True)
class OdpowiedziZadaniaTp:
    dzien_zadania: date | None


# Kod tematu tworzy rodzaj `cit.<kod>`, a pole z `kwoty` idzie jako kwota wpisana, nie oświadczenie.
TEMAT_DOKUMENTACJI: Temat[OdpowiedziDokumentacjiTp] = Temat(
    kod="dokumentacja_tp",
    typ=OdpowiedziDokumentacjiTp,
    kwoty=("przychody_grupy",),
)
TEMAT_ZADANIA: Temat[OdpowiedziZadaniaTp] = Temat(
    kod="dokumentacja_tp_zadanie",
    typ=OdpowiedziZadaniaTp,
    kwoty=(),
)


@dataclass(frozen=True, slots=True)
class DodajTransakcjeTp:
    od: date
    do: date
    nazwa: str
    rodzaj: RodzajTransakcji
    strona: StronaTransakcji
    # Kwota w walucie, w której wystawiono dokument, bez VAT.
    kwota: Decimal
    # Kod waluty albo PLN. Dla PLN kurs się nie pobiera.
    waluta: str
    # Kurs NBP bierze się z ostatniego dnia roboczego przed tym dniem, jak w art. 11k ust. 4.
    dzien_operacji: date
    powiazany: bool
    raj: bool | None
    zwolnienie: bool
    # Brak podstawy i pusty tekst znaczą to samo, bo pole nieobowiązkowe bez wpisu przychodzi jako None.
    podstawa_zwolnienia: str | None


@dataclass(frozen=True, slots=True)
class CofnijTransakcjeTp:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazTransakcjeTp:
    od: date
    do: date


@dataclass(frozen=True, slots=True)
class ListaTransakcjiTp:
    wiersze: tuple[TransakcjaTp, ...]
    # Strona czyta uwagi z każdej listy, także pustej (kontrakt WynikLista)
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapiszDaneDokumentacjiTp:
    od: date
    do: date
    mikro_lub_maly: bool | None
    konsolidacja: bool
    skonsolidowane_sprawozdanie: bool
    przychody_grupy: Decimal | None
    dzien_ostatniej_analizy: date | None


@dataclass(frozen=True, slots=True)
class ZapiszZadanieTp:
    od: date
    do: date
    dzien_zadania: date

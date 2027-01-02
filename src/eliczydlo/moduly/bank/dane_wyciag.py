"""Polecenia i wyniki wyciągów: wgranie pliku, rozjazdy salda, wyjaśnienia i salda. Same wartości, bez bazy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik

# Większy plik nie wchodzi do bazy, a limit pilnuje też pole formularza w deklaracji operacji.
LIMIT_PLIKU_WYCIAGU_BAJTOW = 20 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class WgrajWyciag:
    plik: Plik
    profil: str | None
    rachunek_id: int | None
    powod_rozjazdu: str | None


@dataclass(frozen=True, slots=True)
class WgranyWyciag:
    id: int
    rachunek: str
    od: date | None
    do: date | None
    nowe: int
    pominiete: int
    podobne: int
    # Różnica salda wyciągu wobec operacji albo ciągłości z poprzednim wyciągiem; None, gdy salda się zgadzają
    rozjazd: Decimal | None


@dataclass(frozen=True, slots=True)
class WynikWgrania:
    wyciagi: tuple[WgranyWyciag, ...]
    uwagi: tuple[str, ...]
    zdanie: str


@dataclass(frozen=True, slots=True)
class Rozjazd:
    # `id` to wyciąg, którego saldo się nie zgadza; `poprzedni_id` to wyciąg przed nim, gdy rozjazd dotyczy ciągłości
    id: int
    poprzedni_id: int | None
    rachunek: str
    dzien: date | None
    oczekiwane: Decimal
    jest: Decimal
    roznica: Decimal
    powod: str | None


@dataclass(frozen=True, slots=True)
class PokazRozjazdy:
    okres: Okres


@dataclass(frozen=True, slots=True)
class ListaRozjazdow:
    wiersze: tuple[Rozjazd, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WyjasnijRozjazd:
    wyciag_id: int
    poprzedni_id: int | None
    powod: str


@dataclass(frozen=True, slots=True)
class CofnijWyjasnienie:
    decyzja_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class SaldoBanku:
    rachunek_id: int
    nazwa: str
    waluta: str | None
    saldo: Decimal | None
    stan_na: date | None
    operacje_po_saldzie: Decimal


@dataclass(frozen=True, slots=True)
class PokazSalda:
    dzien: date


@dataclass(frozen=True, slots=True)
class ListaSald:
    wiersze: tuple[SaldoBanku, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapisanaDecyzja:
    id: int

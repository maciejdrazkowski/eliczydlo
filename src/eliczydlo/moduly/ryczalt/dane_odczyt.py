"""Dane odczytu ewidencji ryczałtu: pytanie o okres, wiersz z częściami i wynik listy.

Kwoty są w złotych w `Decimal`. Część wiersza ma stawkę i kwotę z wpisu sprzed zmniejszeń, więc suma części równa się
kwocie wiersza. Ewidencja jest całej firmy, przed udziałem i podziałem.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu, RodzajZapisu
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class PokazEwidencje:
    # Miesiąc, rok albo ciąg miesięcy jednego roku.
    okres: Okres


@dataclass(frozen=True, slots=True)
class CzescWiersza:
    stawka: Decimal
    # Ze znakiem: część storna i zmniejszenia jest ujemna.
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class WierszEwidencji:
    id: int
    # Numer w roku, tylko dla działalności. Najem prywatny do ewidencji nie należy, więc ma `None`.
    lp: int | None
    data_wpisu: date
    data_uzyskania: date
    nr_ksef: str | None
    numer_dowodu: str
    kontrahent_kraj: str | None
    kontrahent_numer: str | None
    bez_kontrahenta: bool | None
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    rodzaj_wpisu: RodzajWpisu
    rodzaj_zapisu: RodzajZapisu
    kwota: Decimal
    # Puste, gdy reguła odmówiła albo wpis jest sprzed 2025 r. Powód jest w `uwagi`.
    czesci: tuple[CzescWiersza, ...]
    # Kraj i numer nabywcy, napis „bez NIP” albo `None`.
    nabywca: str | None
    # Stawki części po przecinku, na przykład „8,5 % i 12,5 %”.
    stawki: str | None
    # Wpis ma storno, które go znosi.
    wycofany: bool
    data_otrzymania: date | None
    uwagi: str | None


@dataclass(frozen=True, slots=True)
class Ewidencja:
    wiersze: tuple[WierszEwidencji, ...]
    # Kwoty działalności i najmu ze znakiem, razem z stornami i zmniejszeniami.
    suma: Decimal
    suma_najmu: Decimal
    # Uwagi wierszy okresu bez powtórzeń, w kolejności wierszy.
    uwagi: tuple[str, ...]

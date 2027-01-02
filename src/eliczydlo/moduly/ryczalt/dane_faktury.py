"""Dane faktury w ewidencji ryczałtu: faktura z modułu `faktury`, kod ujęcia i propozycja dla doradcy.

Ryczałt nie importuje modułu `faktury`, tylko dostaje `FakturaDoEwidencji` od wołającego. Kwoty są w złotych
w `Decimal`, a do bazy idą w groszach przez `silnik.kwoty.na_grosze`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.propozycja import GrupaPozycji, WariantPozycji


@dataclass(frozen=True, slots=True)
class FakturaDoEwidencji:
    faktura_id: int
    # `None` znaczy, że faktura nie ma zapłaty, więc wpis nie wynika z zapłaty.
    zaplata_id: int | None
    dzien: date
    numer: str
    nr_ksef: str | None
    # Netto w złotych. U zwolnionego z VAT cała kwota faktury, a przy metodzie kasowej część zapłacona.
    kwota: Decimal
    nabywca_kraj: str | None
    nabywca_numer: str | None


@dataclass(frozen=True, slots=True)
class KodUjecia:
    punkt: Punkt
    zrodlo: ZrodloPrzychodu
    # `None` znaczy brak odpowiedzi o podmiot powiązany.
    powiazany: bool | None


@dataclass(frozen=True, slots=True)
class PropozycjaPrzychodu:
    grupa: GrupaPozycji
    # Kod ujęcia w postaci `<punkt>:<źródło>:<tak|nie|->`. Brak kodu dopuszczają tylko grupy ODPOWIEDZ i ZABLOKOWANE.
    kod: str | None
    warianty: tuple[WariantPozycji, ...]
    # Powód odmowy ustawia się tylko dla pozycji zablokowanej.
    powod: OpisOdmowy | None
    zostalo: Decimal
    # Zapis stałej reguły, którego trzeba przed ujęciem. Pusty tekst znaczy, że reguły nie ma.
    operacja_reguly: str
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class KorektaFaktury:
    faktura_korygujaca_id: int
    faktura_pierwotna_id: int
    numer: str
    dzien: date
    # Kwota zmniejszenia, dodatnia.
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class WpisFaktury:
    faktura_id: int
    wpis_id: int
    # `None` znaczy, że wpis nie wynika z zapłaty.
    zaplata_id: int | None
    data_uzyskania: date
    # Kwota ze znakiem, ujemna dla zmniejszenia.
    kwota: Decimal

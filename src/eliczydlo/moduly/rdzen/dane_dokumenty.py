"""Typy wyszukiwania dokumentów dla rdzenia: czego szukać i jaki wiersz wraca.

Na razie są tu typy odczytu faktur. Pozostałe typy celów dopisuje N10-1-31.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class CelDokumentu(Enum):
    FAKTURA_SPRZEDAZY = "faktura_sprzedazy"
    FAKTURA_ZAKUPU = "faktura_zakupu"
    WYCIAG = "wyciag_pozycja"
    SRODEK_TRWALY = "srodek_trwaly"
    WPLATA = "wplata"
    UMOWA = "umowa"


@dataclass(frozen=True, slots=True)
class SzukajWpisu:
    """Kryteria wyszukiwania. Wyniki są uszeregowane, a nie odfiltrowane: pierwsze są najbliższe podanym wartościom."""

    cel: CelDokumentu
    tekst: str | None
    kwota: Decimal | None
    dzien: date | None
    limit: int = 20


@dataclass(frozen=True, slots=True)
class TrafienieWpisu:
    """Wiersz dokumentu do wskazania w wpisie. `numer` jest pusty, gdy dokument nie ma jeszcze numeru."""

    cel: CelDokumentu
    wiersz_id: int
    numer: str
    opis: str
    dzien: date | None
    kwota: Decimal | None
    zaksiegowany: bool

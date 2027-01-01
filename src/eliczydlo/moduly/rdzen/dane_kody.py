"""Dane kodów tytułu ubezpieczenia i wykazów urzędów skarbowych: klucze tabel, wykaz i urząd."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

# Klucze tabel z `dane/rdzen.toml`. Nazwy kodów leżą w wierszach tabel, a tu tylko ich klucze.
KLUCZ_KODY_TYTULU = "rdzen.kody_tytulu"
KLUCZ_KODY_TYTULU_PRAWO = "rdzen.kody_tytulu_prawo"
KLUCZ_KODY_TYTULU_NIEPELNOSPRAWNOSC = "rdzen.kody_tytulu_niepelnosprawnosc"

KATALOG_SCHEMATOW: Path = Path(__file__).resolve().parent / "schematy"


class WykazUrzedow(Enum):
    """Wykaz kodów urzędów z pliku schematu. Wartość to nazwa pliku w `schematy/`."""

    # Pełny słownik MF, 400 kodów. Z niego biorą wybór JPK i PIT-4R.
    PELNY = "KodyUrzedowSkarbowych_v8-0E.xsd"
    # Wariant ExWUS, 379 kodów. Schemat PIT-36L importuje właśnie ten wykaz.
    BEZ_WYSPECJALIZOWANYCH = "KodyUrzedowSkarbowychExWUS_v8-0E.xsd"


@dataclass(frozen=True, slots=True)
class Urzad:
    """Kod urzędu skarbowego z wykazu i jego nazwa z dokumentacji schematu."""

    kod: str
    nazwa: str

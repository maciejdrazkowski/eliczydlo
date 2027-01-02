"""Dane ewidencji przychodów ryczałtu: rodzaj wpisu i zapisu, pozycje dowodu i wynik dodania.

Kwoty są w złotych w `Decimal`. Do bazy idą w groszach przez `silnik.kwoty.na_grosze`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.silnik.okres import Okres


class RodzajWpisu(Enum):
    PRZYCHOD = "przychod"
    ZMNIEJSZENIE = "zmniejszenie"
    ROZNICA_KURSOWA = "roznica_kursowa"
    ZBYCIE = "zbycie"


class RodzajZapisu(Enum):
    PIERWOTNY = "pierwotny"
    STORNO = "storno"
    POPRAWKA = "poprawka"


@dataclass(frozen=True, slots=True)
class PozycjaPrzychodu:
    punkt: Punkt
    # Kwota z dowodu razem z VAT. Przy najmie prywatnym to pieniądze otrzymane albo postawione do dyspozycji.
    kwota: Decimal
    # `None` znaczy, że pola nie wpisano. Najem prywatny go nie ma, więc zostaje puste.
    vat_nalezny: Decimal | None
    # `None` znaczy brak odpowiedzi. Od tej odpowiedzi zależy punkt 1b i punkt 4 od 2027 r.
    powiazany: bool | None


@dataclass(frozen=True, slots=True)
class DodajPrzychod:
    data_uzyskania: date
    numer_dowodu: str
    zrodlo: ZrodloPrzychodu
    bez_kontrahenta: bool | None
    nr_ksef: str | None
    kontrahent_kraj: str | None
    kontrahent_numer: str | None
    data_otrzymania: date | None
    uwagi: str | None
    pozycje: tuple[PozycjaPrzychodu, ...]
    # Dokument zwiększa przychód z wcześniejszego okresu, więc data uzyskania wraca do ostatniego dnia ewidencji.
    korekta_zwiekszajaca: bool = False
    # Faktura i zapłata, z których powstał wpis. `None` znaczy wpis ręczny.
    faktura_sprzedazy_id: int | None = None
    zaplata_id: int | None = None


@dataclass(frozen=True, slots=True)
class WynikWpisu:
    wpisy: tuple[int, ...]
    numer_dowodu: str
    data_uzyskania: date
    miesiac: Okres
    kwota_razem: Decimal
    uwagi: tuple[str, ...]

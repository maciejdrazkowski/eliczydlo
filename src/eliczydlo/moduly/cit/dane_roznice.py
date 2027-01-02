"""Różnice podatkowe CIT: rodzaje, kategorie NKUP, polecenia usługi i jej wyniki.

Wartość każdego Enuma to zapis w bazie, bo CHECK tabeli `roznica_podatkowa` wymienia te same napisy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.okres import Okres


class RodzajRoznicy(Enum):
    NKUP = "nkup"
    PRZYCHOD_NIEPODATKOWY = "przychod_niepodatkowy"
    KOSZT_PODATKOWY_SPOZA_KSIAG = "koszt_podatkowy_spoza_ksiag"
    PRZYCHOD_PODATKOWY_SPOZA_KSIAG = "przychod_podatkowy_spoza_ksiag"


class ZrodloPrzychodow(Enum):
    INNE = "inne"
    KAPITALOWE = "kapitalowe"


class CharakterRoznicy(Enum):
    TRWALY = "trwaly"
    PRZEJSCIOWY = "przejsciowy"


class StanRoznicy(Enum):
    CZEKA_NA_ODPOWIEDZ = "czeka_na_odpowiedz"
    ZAPISANA = "zapisana"
    W_ZLOZONYM_CIT8 = "w_zlozonym_cit8"


class KategoriaNkup(Enum):
    REPREZENTACJA = "reprezentacja"
    DAROWIZNA = "darowizna"
    PODATEK_DOCHODOWY = "podatek_dochodowy"
    GRZYWNA = "grzywna"
    OPLATA_SANKCYJNA = "oplata_sankcyjna"
    VAT = "vat"
    INNA = "inna"
    SAMOCHOD_ODPIS = "samochod_odpis"
    SAMOCHOD_UBEZPIECZENIE = "samochod_ubezpieczenie"
    SAMOCHOD_OPLATY = "samochod_oplaty"
    SAMOCHOD_UZYWANIE = "samochod_uzywanie"
    ODSETKI_NIEZAPLACONE = "odsetki_niezaplacone"
    KAPITAL_WLASNY = "kapital_wlasny"
    DLUG_NA_NABYCIE_SPOLKI = "dlug_na_nabycie_spolki"
    DLUG_NA_KAPITAL = "dlug_na_kapital"
    ODPIS_NALEZNOSCI = "odpis_naleznosci"
    ODPIS_SFINANSOWANY = "odpis_sfinansowany"
    PLATNOSC_BEZ_RACHUNKU = "platnosc_bez_rachunku"
    ROZNICA_KURSOWA = "roznica_kursowa"
    AMORTYZACJA = "amortyzacja"
    WYNAGRODZENIA_I_SKLADKI = "wynagrodzenia_i_skladki"


@dataclass(frozen=True, slots=True)
class PozycjaRoznicy:
    rodzaj: RodzajRoznicy
    zrodlo: ZrodloPrzychodow
    # Kwota dodatnia, w złotych z groszami.
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class DaneRoznicOkresu:
    pozycje: tuple[PozycjaRoznicy, ...]


@dataclass(frozen=True, slots=True)
class DaneKategorii:
    kategoria: KategoriaNkup
    kwota: Decimal
    kwota_wyjatku: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneRoznicyAmortyzacji:
    odpis_bilansowy: Decimal
    odpis_podatkowy: Decimal


@dataclass(frozen=True, slots=True)
class DodajRoznice:
    rodzaj: RodzajRoznicy
    zrodlo: ZrodloPrzychodow
    kategoria: KategoriaNkup | None
    data_ujecia: date
    kwota: Decimal
    opis: str
    charakter: CharakterRoznicy | None = None
    rok_ujecia_w_ksiegach: int | None = None
    dekret_id: int | None = None
    dotyczy_id: int | None = None
    okres_dra: Okres | None = None
    pozycja_placy_id: int | None = None
    ppk: bool = False


@dataclass(frozen=True, slots=True)
class DodajNkup:
    kategoria: KategoriaNkup
    zrodlo: ZrodloPrzychodow
    charakter: CharakterRoznicy
    data_ujecia: date
    kwota: Decimal
    kwota_wyjatku: Decimal | None
    opis: str
    rok_ujecia_w_ksiegach: int | None
    dekret_id: int | None


@dataclass(frozen=True, slots=True)
class CofnijRoznice:
    roznica_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class OdwrocRoznice:
    roznica_id: int
    data_ujecia: date


@dataclass(frozen=True, slots=True)
class UzupelnijRoznice:
    roznica_id: int
    charakter: CharakterRoznicy | None
    rok_ujecia_w_ksiegach: int | None
    nieujete_w_ksiegach: bool


@dataclass(frozen=True, slots=True)
class PokazRoznice:
    # Okres, którego dotyczy lista: różnice o dacie ujęcia w tym okresie.
    rok: Okres


@dataclass(frozen=True, slots=True)
class ZapisanaRoznica:
    id: int
    rodzaj: RodzajRoznicy
    kwota: Decimal
    data_ujecia: date
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WierszRoznicy:
    id: int
    data_ujecia: date
    rodzaj: RodzajRoznicy
    kategoria: KategoriaNkup | None
    zrodlo: ZrodloPrzychodow
    kwota: Decimal
    opis: str
    charakter: CharakterRoznicy | None
    rok_ujecia_w_ksiegach: int | None
    nieujete_w_ksiegach: bool
    dotyczy_id: int | None
    stan: StanRoznicy
    # Pusty tekst znaczy, że cofnięcie jest wolne.
    powod_blokady: str


@dataclass(frozen=True, slots=True)
class ListaRoznic:
    wiersze: tuple[WierszRoznicy, ...]
    uwagi: tuple[str, ...]
